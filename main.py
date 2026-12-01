import os
import json
import asyncio
import sqlite3
import discord
from discord import app_commands
from discord.ext import commands

# Guarda os convites
convites_antes = {}

# COLOCA O ID DO CANAL ONDE VAI APARECER O LOG
CANAL_LOGS_CONVITE = 1574458624460455974 # <-- troca pelo ID do seu canal #logs

ARQUIVO_PIX = "pix_config.json"

def carregar_pix():
    if os.path.exists(ARQUIVO_PIX):
        with open(ARQUIVO_PIX, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def salvar_pix(dados):
    with open(ARQUIVO_PIX, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=4, ensure_ascii=False)


TOKEN = os.getenv("DISCORD_TOKEN")
CARGO_MEDIADOR = "Mediador"
CATEGORIA_PARTIDAS = "🔥 Apostados"
CATEGORIA_TICKETS = "🎫 Tickets"
CANAL_LOGS = "logs-apostado"      # opcional: se o canal existir, o bot registra os eventos
TAXA_PADRAO = 10                  # % sobre o total apostado
DB_FILE = "apostado.db"
MODOS = {"1v1": 1, "2v2": 2, "3v3": 3, "4v4": 4}
COR = 0xFF4B2B                    # cor principal dos embeds
# ==========================================

db = sqlite3.connect(DB_FILE, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY, balance INTEGER DEFAULT 0,
    wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS matches(
    id INTEGER PRIMARY KEY AUTOINCREMENT, creator INTEGER, value INTEGER,
    size INTEGER, status TEXT DEFAULT 'aberta', fee INTEGER DEFAULT 0,
    winner TEXT, room TEXT, channel_id INTEGER);
CREATE TABLE IF NOT EXISTS players(
    match_id INTEGER, user_id INTEGER, team TEXT,
    PRIMARY KEY(match_id, user_id));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value INTEGER);
CREATE TABLE IF NOT EXISTS queues(
    id INTEGER PRIMARY KEY AUTOINCREMENT, value INTEGER, size INTEGER);
CREATE TABLE IF NOT EXISTS queue_players(
    panel_id INTEGER, user_id INTEGER, PRIMARY KEY(panel_id, user_id));
""")
try:  # migração caso você tenha o banco da v1
    db.execute("ALTER TABLE matches ADD COLUMN channel_id INTEGER")
except sqlite3.OperationalError:
    pass
db.execute("INSERT OR IGNORE INTO settings VALUES('taxa', ?)", (TAXA_PADRAO,))
db.execute("INSERT OR IGNORE INTO settings VALUES('cofre', 0)")
db.commit()


# ================= HELPERS =================
def ensure_user(uid):
    db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
    db.commit()


def balance(uid):
    ensure_user(uid)
    return db.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()[0]


def add_balance(uid, amount):
    ensure_user(uid)
    db.execute("UPDATE users SET balance = balance + ? WHERE id=?", (amount, uid))
    db.commit()


def setting(key):
    return db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()[0]


def set_setting(key, value):
    db.execute("UPDATE settings SET value=? WHERE key=?", (value, key))
    db.commit()


def is_mediador(member):
    if member.guild_permissions.administrator:
        return True
    return any(r.name == CARGO_MEDIADOR for r in member.roles)


def team_members(mid, team):
    rows = db.execute("SELECT user_id FROM players WHERE match_id=? AND team=?",
                      (mid, team)).fetchall()
    return [r[0] for r in rows]


def premio_por_jogador(value, size):
    pote = value * size * 2
    taxa = pote * setting("taxa") // 100
    return (pote - taxa) // size


def fmt_team(mid, team, size):
    ids = team_members(mid, team)
    linhas = [f"👤 <@{i}>" for i in ids] + ["▫️ `vaga livre`"] * (size - len(ids))
    return "\n".join(linhas)


async def get_member(guild, uid):
    m = guild.get_member(uid)
    if m:
        return m
    try:
        return await guild.fetch_member(uid)
    except discord.HTTPException:
        return None


async def get_category(guild, name):
    cat = discord.utils.get(guild.categories, name=name)
    return cat or await guild.create_category(name)


def overwrites_for(guild, members):
    ow = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                              manage_channels=True, embed_links=True),
    }
    role = discord.utils.get(guild.roles, name=CARGO_MEDIADOR)
    if role:
        ow[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    for m in members:
        if m:
            ow[m] = discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                attach_files=True)
    return ow


async def log(guild, texto):
    ch = discord.utils.get(guild.text_channels, name=CANAL_LOGS)
    if ch:
        try:
            await ch.send(embed=discord.Embed(description=texto, color=0x2B2D31,
                                              timestamp=discord.utils.utcnow()))
        except discord.HTTPException:
            pass


async def fechar_canal(channel):
    db.execute("UPDATE matches SET channel_id=NULL WHERE channel_id=?", (channel.id,))
    db.commit()
    try:
        await channel.delete()
    except discord.HTTPException:
        pass


async def delayed_close(channel, segundos=600):
    await asyncio.sleep(segundos)
    await fechar_canal(channel)


# ================= EMBEDS =================
def build_embed(mid):
    m = db.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
    status = {"aberta": ("🟢 ABERTA", 0x2ECC71), "em_andamento": ("🟡 EM ANDAMENTO", 0xF1C40F),
              "finalizada": ("🔵 FINALIZADA", 0x3498DB), "cancelada": ("🔴 CANCELADA", 0xE74C3C)}
    txt, cor = status.get(m["status"], ("—", 0x95A5A6))
    e = discord.Embed(
        title=f"🔥 APOSTADO #{mid} • {m['size']}v{m['size']}",
        description=(f"```{txt}```"
                     f"💰 **Valor por jogador:** `{m['value']}` moedas\n"
                     f"🏆 **Prêmio por vencedor:** `{premio_por_jogador(m['value'], m['size'])}` moedas"),
        color=cor, timestamp=discord.utils.utcnow())
    e.add_field(name="🅰️ TIME A", value=fmt_team(mid, "A", m["size"]), inline=True)
    e.add_field(name="⚔️", value="**VS**", inline=True)
    e.add_field(name="🅱️ TIME B", value=fmt_team(mid, "B", m["size"]), inline=True)
    if m["room"]:
        e.add_field(name="🎮 Sala", value=m["room"], inline=False)
    if m["winner"]:
        e.add_field(name="👑 Vencedor", value=f"**Time {m['winner']}**", inline=False)
    e.set_footer(text="Sistema de Apostados")
    return e


def build_panel_embed(pid, guild=None):
    q = db.execute("SELECT * FROM queues WHERE id=?", (pid,)).fetchone()
    rows = db.execute("SELECT user_id FROM queue_players WHERE panel_id=? ORDER BY rowid",
                      (pid,)).fetchall()
    need = q["size"] * 2
    barra = "🟥" * len(rows) + "⬛" * (need - len(rows))
    lista = "\n".join(f"`{i}.` <@{r[0]}>" for i, r in enumerate(rows, 1)) or "*Fila vazia — seja o primeiro!*"
    e = discord.Embed(
        title=f"🔥 FILA APOSTADO • {q['size']}v{q['size']}",
        description=f"{barra}  **{len(rows)}/{need}**\n\n"
                    f"💰 **Valor:** `{q['value']}` moedas por jogador\n"
                    f"🏆 **Prêmio:** `{premio_por_jogador(q['value'], q['size'])}` moedas por vencedor\n"
                    f"💸 **Taxa:** `{setting('taxa')}%`",
        color=COR, timestamp=discord.utils.utcnow())
    e.add_field(name="📋 Jogadores na fila", value=lista, inline=False)
    e.set_footer(text="Quando a fila encher, um canal privado é criado automaticamente")
    if guild and guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    return e


# ================= LÓGICA DE PARTIDA =================
async def abrir_canal_partida(guild, mid):
    ids = team_members(mid, "A") + team_members(mid, "B")
    membros = [await get_member(guild, u) for u in ids]
    cat = await get_category(guild, CATEGORIA_PARTIDAS)
    ch = await guild.create_text_channel(f"apostado-{mid}", category=cat,
                                         overwrites=overwrites_for(guild, membros),
                                         topic=f"match:{mid}")
    db.execute("UPDATE matches SET channel_id=? WHERE id=?", (ch.id, mid))
    db.commit()
    role = discord.utils.get(guild.roles, name=CARGO_MEDIADOR)
    mencoes = " ".join(f"<@{u}>" for u in ids) + (f" {role.mention}" if role else "")
    await ch.send(
        content=mencoes,
        embed=discord.Embed(
            title="📌 Como funciona",
            description="1️⃣ O criador envia a sala em **🎮 Enviar sala**\n"
                        "2️⃣ Joguem a partida e enviem as provas aqui\n"
                        "3️⃣ O **mediador** confirma o vencedor pelos botões\n"
                        "4️⃣ O prêmio cai automaticamente no saldo",
            color=COR))
    await ch.send(embed=build_embed(mid), view=ControlView(mid))
    await log(guild, f"🔥 Partida **#{mid}** iniciada em {ch.mention}")
    return ch


def finalize_match(mid, win):
    m = db.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
    if not m or m["status"] != "em_andamento":
        return "❌ Partida não está em andamento."
    lose = "B" if win == "A" else "A"
    pote = m["value"] * m["size"] * 2
    taxa = pote * setting("taxa") // 100
    premio = (pote - taxa) // m["size"]
    resto = (pote - taxa) - premio * m["size"]
    for uid in team_members(mid, win):
        add_balance(uid, premio)
        db.execute("UPDATE users SET wins = wins + 1 WHERE id=?", (uid,))
    for uid in team_members(mid, lose):
        db.execute("UPDATE users SET losses = losses + 1 WHERE id=?", (uid,))
    set_setting("cofre", setting("cofre") + taxa + resto)
    db.execute("UPDATE matches SET status='finalizada', winner=?, fee=? WHERE id=?", (win, taxa, mid))
    db.commit()
    return premio


def cancel_match(mid):
    m = db.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
    if not m or m["status"] not in ("aberta", "em_andamento"):
        return False
    for uid in team_members(mid, "A") + team_members(mid, "B"):
        add_balance(uid, m["value"])
    db.execute("UPDATE matches SET status='cancelada' WHERE id=?", (mid,))
    db.commit()
    return True


# ================= VIEWS =================
class SalaModal(discord.ui.Modal, title="Enviar sala"):
    id_sala = discord.ui.TextInput(label="ID da sala", max_length=30)
    senha = discord.ui.TextInput(label="Senha", required=False, max_length=30)

    def __init__(self, mid):
        super().__init__()
        self.mid = mid

    async def on_submit(self, interaction: discord.Interaction):
        texto = f"ID: `{self.id_sala.value}` | Senha: `{self.senha.value or 'sem senha'}`"
        db.execute("UPDATE matches SET room=? WHERE id=?", (texto, self.mid))
        db.commit()
        ids = team_members(self.mid, "A") + team_members(self.mid, "B")
        await interaction.response.send_message(
            content=" ".join(f"<@{u}>" for u in ids),
            embed=discord.Embed(title="🎮 SALA LIBERADA", description=texto, color=0x2ECC71))


class ControlView(discord.ui.View):
    """Botões dentro do canal da partida."""

    def __init__(self, mid):
        super().__init__(timeout=None)
        self.mid = mid
        specs = [("Time A venceu", "🅰️", discord.ButtonStyle.success, "A"),
                 ("Time B venceu", "🅱️", discord.ButtonStyle.success, "B"),
                 ("Enviar sala", "🎮", discord.ButtonStyle.primary, "sala"),
                 ("Cancelar", "🚫", discord.ButtonStyle.danger, "cancel"),
                 ("Fechar canal", "🔒", discord.ButtonStyle.secondary, "close")]
        for label, emoji, style, key in specs:
            b = discord.ui.Button(label=label, emoji=emoji, style=style,
                                  custom_id=f"ctl:{mid}:{key}")
            b.callback = self.make_cb(key)
            self.add_item(b)

    def make_cb(self, key):
        async def cb(interaction: discord.Interaction):
            mid = self.mid
            m = db.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
            if key == "sala":
                if m["status"] != "em_andamento":
                    return await interaction.response.send_message("❌ Partida encerrada.", ephemeral=True)
                if interaction.user.id != m["creator"] and not is_mediador(interaction.user):
                    return await interaction.response.send_message("❌ Só o criador ou mediador.", ephemeral=True)
                return await interaction.response.send_modal(SalaModal(mid))

            if not is_mediador(interaction.user):
                return await interaction.response.send_message("❌ Apenas mediadores.", ephemeral=True)

            if key in ("A", "B"):
                res = finalize_match(mid, key)
                if isinstance(res, str):
                    return await interaction.response.send_message(res, ephemeral=True)
                await interaction.response.send_message(
                    content=f"🏆 **Time {key} venceu!** Cada vencedor recebeu `{res}` moedas.",
                    embed=build_embed(mid))
                await log(interaction.guild, f"🏆 Partida **#{mid}** — Time {key} venceu (mediador: {interaction.user.mention})")
                await interaction.channel.send("🔒 O canal fecha sozinho em 10 min ou use **Fechar canal**.")
                asyncio.create_task(delayed_close(interaction.channel))

            elif key == "cancel":
                if not cancel_match(mid):
                    return await interaction.response.send_message("❌ Não dá pra cancelar.", ephemeral=True)
                await interaction.response.send_message("🚫 Partida cancelada. Moedas devolvidas.",
                                                        embed=build_embed(mid))
                await log(interaction.guild, f"🚫 Partida **#{mid}** cancelada por {interaction.user.mention}")
                asyncio.create_task(delayed_close(interaction.channel, 300))

            elif key == "close":
                if m["status"] == "em_andamento":
                    return await interaction.response.send_message("❌ Finalize ou cancele antes.", ephemeral=True)
                await interaction.response.send_message("🔒 Fechando em 3 segundos...")
                await asyncio.sleep(3)
                await fechar_canal(interaction.channel)
        return cb


class MatchView(discord.ui.View):
    """Apostado manual (/apostado) com escolha de time."""

    def __init__(self, mid, message=None):
        self.mid = mid
        self.message = message
        super().__init__(timeout=None)
        sair = discord.ui.Button(label="Sair", style=discord.ButtonStyle.secondary, custom_id=f"sair:{mid}")
        sair.callback = self.sair_partida
        self.add_item(sair)
        for label, team, style in (("Entrar no time 1", 1, discord.ButtonStyle.primary),
                                   ("Entrar no time 2", 2, discord.ButtonStyle.danger)):
            b = discord.ui.Button(label=label, style=style, custom_id=f"ap:{mid}:{team}")
            b.callback = self.entrar_time
            self.add_item(b)

    def make_join(self, team):
        async def callback(interaction: discord.Interaction):
            mid, uid = self.mid, interaction.user.id
            m = db.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
            if not m or m["status"] != "aberta":
                return await interaction.response.send_message("❌ Partida indisponível.", ephemeral=True)
            if db.execute("SELECT 1 FROM players WHERE match_id=? AND user_id=?", (mid, uid)).fetchone():
                return await interaction.response.send_message("❌ Você já está nela.", ephemeral=True)
            if len(team_members(mid, team)) >= m["size"]:
                return await interaction.response.send_message("❌ Time cheio.", ephemeral=True)
            if balance(uid) < m["value"]:
                return await interaction.response.send_message("❌ Saldo insuficiente.", ephemeral=True)
            add_balance(uid, -m["value"])
            db.execute("INSERT INTO players VALUES(?,?,?)", (mid, uid, team))
            total = db.execute("SELECT COUNT(*) FROM players WHERE match_id=?", (mid,)).fetchone()[0]
            cheio = total == m["size"] * 2
            if cheio:
                db.execute("UPDATE matches SET status='em_andamento' WHERE id=?", (mid,))
            db.commit()
            if not cheio:
                return await interaction.response.edit_message(embed=build_embed(mid), view=self)
            await interaction.response.edit_message(embed=build_embed(mid), view=None)
            ch = await abrir_canal_partida(interaction.guild, mid)
            await interaction.followup.send(f"🔥 Partida #{mid} completa! Vão para {ch.mention}")
        return callback

    async def leave(self, interaction: discord.Interaction):
        mid, uid = self.mid, interaction.user.id
        m = db.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
        if not m or m["status"] != "aberta":
            return await interaction.response.send_message("❌ Não dá pra sair agora.", ephemeral=True)
        if not db.execute("SELECT 1 FROM players WHERE match_id=? AND user_id=?", (mid, uid)).fetchone():
            return await interaction.response.send_message("❌ Você não está nela.", ephemeral=True)
        db.execute("DELETE FROM players WHERE match_id=? AND user_id=?", (mid, uid))
        db.commit()
        add_balance(uid, m["value"])
        await interaction.response.edit_message(embed=build_embed(mid), view=self)


# ================= TICKETS DE SUPORTE =================
class TicketModal(discord.ui.Modal, title="Abrir ticket"):
    assunto = discord.ui.TextInput(label="Assunto", max_length=100)
    detalhes = discord.ui.TextInput(label="Descreva o problema", style=discord.TextStyle.paragraph,
                                    max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        guild, user = interaction.guild, interaction.user
        for ch in guild.text_channels:
            if ch.topic == f"ticket:{user.id}":
                return await interaction.response.send_message(
                    f"❌ Você já tem um ticket aberto: {ch.mention}", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        cat = await get_category(guild, CATEGORIA_TICKETS)
        ch = await guild.create_text_channel(f"ticket-{user.name}"[:90], category=cat,
                                             overwrites=overwrites_for(guild, [user]),
                                             topic=f"ticket:{user.id}")
        role = discord.utils.get(guild.roles, name=CARGO_MEDIADOR)
        e = discord.Embed(title=f"🎫 {self.assunto.value}", description=self.detalhes.value,
                          color=COR, timestamp=discord.utils.utcnow())
        e.set_author(name=user.display_name, icon_url=user.display_avatar.url)
        e.set_footer(text="Aguarde, a equipe já vai te atender")
        await ch.send(content=f"{user.mention} {role.mention if role else ''}", embed=e,
                      view=TicketCloseView())
        await log(guild, f"🎫 Ticket aberto por {user.mention}: **{self.assunto.value}** ({ch.mention})")
        await interaction.followup.send(f"✅ Ticket criado: {ch.mention}", ephemeral=True)


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Abrir Ticket", emoji="🎫", style=discord.ButtonStyle.primary,
                       custom_id="ticket:open")
    async def abrir(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TicketModal())


class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Fechar ticket", emoji="🔒", style=discord.ButtonStyle.danger,
                       custom_id="ticket:close")
    async def fechar(self, interaction: discord.Interaction, button: discord.ui.Button):
        dono = (interaction.channel.topic or "") == f"ticket:{interaction.user.id}"
        if not (dono or is_mediador(interaction.user)):
            return await interaction.response.send_message("❌ Sem permissão.", ephemeral=True)
        await interaction.response.send_message("🔒 Ticket será fechado em 5 segundos...")
        await log(interaction.guild, f"🔒 Ticket `{interaction.channel.name}` fechado por {interaction.user.mention}")
        await asyncio.sleep(5)
        await interaction.channel.delete()


# ================= BOT =================
class Bot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        self.add_view(TicketPanelView())
        self.add_view(TicketCloseView())
        for r in db.execute("SELECT id FROM queues").fetchall():
            self.add_view(QueueView(r["id"]))
        for r in db.execute("SELECT id FROM matches WHERE status='aberta'").fetchall():
            self.add_view(MatchView(r["id"]))
        for r in db.execute("SELECT id FROM matches WHERE channel_id IS NOT NULL").fetchall():
            self.add_view(ControlView(r["id"]))
        await self.tree.sync()

    async def on_ready(self):
        print(f"✅ Online como {self.user}")


bot = Bot()


# ================= COMANDOS: ECONOMIA =================
@bot.tree.command(name="saldo", description="Ver seu saldo ou de outro membro")
async def saldo(interaction: discord.Interaction, membro: discord.Member = None):
    membro = membro or interaction.user
    e = discord.Embed(title="💰 Carteira", description=f"{membro.mention}\n# `{balance(membro.id)}` moedas",
                      color=COR)
    e.set_thumbnail(url=membro.display_avatar.url)
    await interaction.response.send_message(embed=e)


@bot.tree.command(name="transferir", description="Transferir moedas")
async def transferir(interaction: discord.Interaction, membro: discord.Member, valor: int):
    if valor <= 0 or membro.id == interaction.user.id or membro.bot:
        return await interaction.response.send_message("❌ Transferência inválida.", ephemeral=True)
    if balance(interaction.user.id) < valor:
        return await interaction.response.send_message("❌ Saldo insuficiente.", ephemeral=True)
    add_balance(interaction.user.id, -valor)
    add_balance(membro.id, valor)
    await interaction.response.send_message(f"✅ {interaction.user.mention} enviou `{valor}` para {membro.mention}.")


@bot.tree.command(name="perfil", description="Ver estatísticas")
async def perfil(interaction: discord.Interaction, membro: discord.Member = None):
    membro = membro or interaction.user
    ensure_user(membro.id)
    u = db.execute("SELECT * FROM users WHERE id=?", (membro.id,)).fetchone()
    total = u["wins"] + u["losses"]
    wr = (u["wins"] / total * 100) if total else 0
    e = discord.Embed(title=f"📊 {membro.display_name}", color=COR)
    e.set_thumbnail(url=membro.display_avatar.url)
    e.add_field(name="💰 Saldo", value=f"`{u['balance']}`")
    e.add_field(name="✅ Vitórias", value=f"`{u['wins']}`")
    e.add_field(name="❌ Derrotas", value=f"`{u['losses']}`")
    e.add_field(name="📈 Winrate", value=f"`{wr:.1f}%`")
    await interaction.response.send_message(embed=e)


@bot.tree.command(name="ranking", description="Top 10 por vitórias")
async def ranking(interaction: discord.Interaction):
    rows = db.execute("SELECT * FROM users ORDER BY wins DESC, balance DESC LIMIT 10").fetchall()
    if not rows:
        return await interaction.response.send_message("Ninguém no ranking ainda.")
    medalhas = ["🥇", "🥈", "🥉"] + ["🔸"] * 7
    linhas = [f"{medalhas[i]} <@{r['id']}> — `{r['wins']}V / {r['losses']}D` • 💰 `{r['balance']}`"
              for i, r in enumerate(rows)]
    await interaction.response.send_message(embed=discord.Embed(
        title="🏆 RANKING", description="\n".join(linhas), color=0xF1C40F))


# ================= COMANDOS: APOSTADO =================
@bot.tree.command(name="apostado", description="Criar um apostado manual (escolhendo o time)")
@app_commands.choices(modo=[app_commands.Choice(name=k, value=k) for k in MODOS])
async def apostado(interaction: discord.Interaction, valor: int, modo: app_commands.Choice[str]):
    if valor <= 0:
        return await interaction.response.send_message("❌ Valor inválido.", ephemeral=True)
    if balance(interaction.user.id) < valor:
        return await interaction.response.send_message("❌ Saldo insuficiente.", ephemeral=True)
    cur = db.execute("INSERT INTO matches(creator, value, size) VALUES(?,?,?)",
                     (interaction.user.id, valor, MODOS[modo.value]))
    mid = cur.lastrowid
    add_balance(interaction.user.id, -valor)
    db.execute("INSERT INTO players VALUES(?,?,?)", (mid, interaction.user.id, "A"))
    db.commit()
    await interaction.response.send_message(embed=build_embed(mid), view=MatchView(mid))


@bot.tree.command(name="partidas", description="Listar partidas ativas")
async def partidas(interaction: discord.Interaction):
    rows = db.execute("SELECT * FROM matches WHERE status IN('aberta','em_andamento') "
                      "ORDER BY id DESC LIMIT 15").fetchall()
    if not rows:
        return await interaction.response.send_message("Nenhuma partida ativa.")
    linhas = [f"**#{r['id']}** • {r['size']}v{r['size']} • 💰 `{r['value']}` • {r['status']}" for r in rows]
    await interaction.response.send_message(embed=discord.Embed(
        title="📋 Partidas ativas", description="\n".join(linhas), color=0x1ABC9C))


@bot.tree.command(name="resultado", description="(Mediador) Finalizar partida")
@app_commands.choices(vencedor=[app_commands.Choice(name="Time A", value="A"),
                                app_commands.Choice(name="Time B", value="B")])
async def resultado(interaction: discord.Interaction, partida: int, vencedor: app_commands.Choice[str]):
    if not is_mediador(interaction.user):
        return await interaction.response.send_message("❌ Apenas mediadores.", ephemeral=True)
    res = finalize_match(partida, vencedor.value)
    if isinstance(res, str):
        return await interaction.response.send_message(res, ephemeral=True)
    await interaction.response.send_message(
        content=f"🏆 Time {vencedor.value} venceu! Cada vencedor recebeu `{res}` moedas.",
        embed=build_embed(partida))
    await log(interaction.guild, f"🏆 Partida **#{partida}** — Time {vencedor.value} venceu")


@bot.tree.command(name="cancelar", description="Cancelar partida e devolver moedas")
async def cancelar(interaction: discord.Interaction, partida: int):
    m = db.execute("SELECT * FROM matches WHERE id=?", (partida,)).fetchone()
    if not m:
        return await interaction.response.send_message("❌ Partida não existe.", ephemeral=True)
    pode = is_mediador(interaction.user) or (interaction.user.id == m["creator"] and m["status"] == "aberta")
    if not pode or not cancel_match(partida):
        return await interaction.response.send_message("❌ Não foi possível cancelar.", ephemeral=True)
    await interaction.response.send_message(f"🚫 Partida #{partida} cancelada. Moedas devolvidas.",
                                            embed=build_embed(partida))


# ================= COMANDOS: ADMIN =================
class FilaNormalView(discord.ui.View):
    def __init__(self, preco: int, modo: str, max_jogadores: int):
        super().__init__(timeout=None)
        self.preco = preco
        self.modo = modo
        self.max_jogadores = max_jogadores
        self.fila = []

    @discord.ui.button(label="Entrar na Fila", style=discord.ButtonStyle.green, custom_id="fila_entrar", emoji="🎮")
    async def entrar(self, interaction: discord.Interaction, button: discord.ui.Button):
        lista = carregar_blacklist()
        if interaction.user.id in lista:
            await interaction.response.send_message("⛔ Você está na blacklist e não pode entrar na fila!", ephemeral=True)
            return
        if interaction.user.id in self.fila:
            await interaction.response.send_message("Você já está na fila!", ephemeral=True)
            return
        self.fila.append(interaction.user.id)
        if len(self.fila) >= self.max_jogadores:
            guild = interaction.guild
            canal = await guild.create_text_channel(f"🎮-partida-{self.modo}-{interaction.user.name}")
            membros = " ".join([f"<@{uid}>" for uid in self.fila])
            await canal.send(f"🎮 **Fila {self.modo} cheia!**\n{membros}\nTicket aberto, boa partida!")
            self.fila.clear()
        await interaction.response.send_message(f"✅ Você entrou! ({len(self.fila)}/{self.max_jogadores}) - {self.modo} - R$ {self.preco}", ephemeral=True)
    async def sair(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id in self.fila:
            self.fila.remove(interaction.user.id)
        await interaction.response.send_message(f"Você saiu da fila! ({len(self.fila)}/{self.max_jogadores})", ephemeral=True)

@bot.tree.command(name="painel_fila", description="Criar painel da fila normal")
@app_commands.describe(preco="Preço da fila", modo="Modo da partida")
@app_commands.choices(modo=[
    app_commands.Choice(name="1v1", value="1v1"),
    app_commands.Choice(name="2v2", value="2v2"),
    app_commands.Choice(name="3v3", value="3v3"),
    app_commands.Choice(name="4v4", value="4v4"),
])
@app_commands.checks.has_permissions(administrator=True)
async def painel_fila(interaction: discord.Interaction, preco: int, modo: app_commands.Choice[str]):
    max_jogadores = {"1v1": 2, "2v2": 2, "3v3": 2, "4v4": 2}[modo.value]
    embed = discord.Embed(
        title="🎮 PAINEL - FILA NORMAL",
        description=f"**💰 Preço:** R$ {preco}\n**⚔️ Modo:** {modo.value}\n**👥 Vagas:** {max_jogadores}\n\nClique no botão para entrar!",
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed, view=FilaNormalView(preco, modo.value, max_jogadores))


# ===== BLACKLIST =====
BLACKLIST_FILE = "blacklist.json"

def carregar_blacklist():
    if not os.path.exists(BLACKLIST_FILE):
        return []
    with open(BLACKLIST_FILE, "r") as f:
        return json.load(f)

def salvar_blacklist(lista):
    with open(BLACKLIST_FILE, "w") as f:
        json.dump(lista, f)

@bot.tree.command(name="blacklist_add", description="Adicionar jogador na blacklist")
@app_commands.checks.has_permissions(administrator=True)
async def blacklist_add(interaction: discord.Interaction, usuario: discord.Member):
    lista = carregar_blacklist()
    if usuario.id in lista:
        await interaction.response.send_message(f"{usuario.mention} já está na blacklist!", ephemeral=True)
        return
    lista.append(usuario.id)
    salvar_blacklist(lista)
    await interaction.response.send_message(f"⛔ {usuario.mention} adicionado na blacklist!", ephemeral=True)

@bot.tree.command(name="blacklist_remove", description="Remover jogador da blacklist")
@app_commands.checks.has_permissions(administrator=True)
async def blacklist_remove(interaction: discord.Interaction, usuario: discord.Member):
    lista = carregar_blacklist()
    if usuario.id in lista:
        lista.remove(usuario.id)
        salvar_blacklist(lista)
        await interaction.response.send_message(f"✅ {usuario.mention} removido da blacklist!", ephemeral=True)
    else:
        await interaction.response.send_message(f"{usuario.mention} não está na blacklist.", ephemeral=True)

@bot.tree.command(name="blacklist_ver", description="Ver quem está na blacklist")
@app_commands.checks.has_permissions(administrator=True)
async def blacklist_ver(interaction: discord.Interaction):
    lista = carregar_blacklist()
    if not lista:
        await interaction.response.send_message("Blacklist vazia!", ephemeral=True)
        return
    texto = "\n".join([f"<@{uid}>" for uid in lista])
    await interaction.response.send_message(f"⛔ **Blacklist:**\n{texto}", ephemeral=True)


@bot.tree.command(name="painel_ticket", description="(Admin) Criar painel de tickets de suporte")
@app_commands.default_permissions(administrator=True)
async def painel_ticket(interaction: discord.Interaction):
    e = discord.Embed(
        title="🎫 CENTRAL DE SUPORTE",
        description="Teve problema com uma partida, pagamento ou outro assunto?\n"
                    "Clique no botão abaixo para abrir um **ticket privado** com a equipe.",
        color=COR)
    if interaction.guild.icon:
        e.set_thumbnail(url=interaction.guild.icon.url)
    await interaction.response.send_message(embed=e, view=TicketPanelView())


@bot.tree.command(name="addsaldo", description="(Admin) Adicionar moedas")
@app_commands.default_permissions(administrator=True)
async def addsaldo(interaction: discord.Interaction, membro: discord.Member, valor: int):
    add_balance(membro.id, valor)
    await interaction.response.send_message(f"✅ +`{valor}` para {membro.mention}. Saldo: `{balance(membro.id)}`")


@bot.tree.command(name="removesaldo", description="(Admin) Remover moedas")
@app_commands.default_permissions(administrator=True)
async def removesaldo(interaction: discord.Interaction, membro: discord.Member, valor: int):
    add_balance(membro.id, -min(valor, balance(membro.id)))
    await interaction.response.send_message(f"✅ Saldo de {membro.mention}: `{balance(membro.id)}`")


@bot.tree.command(name="taxa", description="(Admin) Definir taxa em %")
@app_commands.default_permissions(administrator=True)
async def taxa(interaction: discord.Interaction, porcentagem: app_commands.Range[int, 0, 50]):
    set_setting("taxa", porcentagem)
    await interaction.response.send_message(f"✅ Taxa definida para `{porcentagem}%`.")


@bot.tree.command(name="cofre", description="(Admin) Total arrecadado em taxas")
@app_commands.default_permissions(administrator=True)
async def cofre(interaction: discord.Interaction):
    await interaction.response.send_message(f"🏦 Cofre: `{setting('cofre')}` moedas.", ephemeral=True)

class PixModal(discord.ui.Modal, title="Configurar Pix"):
    nome = discord.ui.TextInput(label="Nome do titular", placeholder="Ex: Rafael Barbosa", max_length=100, required=True)
    chave = discord.ui.TextInput(label="Chave Pix", placeholder="CPF, telefone, email ou chave aleatória", max_length=200, required=True)
    tipo = discord.ui.TextInput(label="Tipo da chave", placeholder="CPF / Telefone / Email / Aleatória", max_length=20, required=True)
    banco = discord.ui.TextInput(label="Banco / Instituição", placeholder="Ex: Nubank, PicPay...", max_length=50, required=False)

    async def on_submit(self, interaction: discord.Interaction):
        dados = carregar_pix()
        dados[str(interaction.user.id)] = {
            "nome": self.nome.value,
            "chave": self.chave.value,
            "tipo": self.tipo.value,
            "banco": self.banco.value,
            "mediador": str(interaction.user)
        }
        salvar_pix(dados)
        await interaction.response.send_message("✅ Seu Pix foi salvo! Agora quando você aceitar uma fila, ele vai ser enviado automático.", ephemeral=True)

@bot.tree.command(name="configurar_pix", description="Configurar o Pix do servidor (só Mediador)")
async def configurar_pix(interaction: discord.Interaction):
    cargos = [c.name.lower() for c in interaction.user.roles]
    if "mediador" not in cargos and not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Só **Mediador** pode usar!", ephemeral=True)
        return
    await interaction.response.send_modal(PixModal())
    
@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"✅ Online como {bot.user}")

# ===== FILA DE MEDIADORES DE PLANTÃO =====
db.execute("CREATE TABLE IF NOT EXISTS fila_mediadores (user_id INTEGER PRIMARY KEY, nome TEXT)")

def pegar_proximo_mediador():
    row = db.execute("SELECT user_id, nome FROM fila_mediadores ORDER BY rowid ASC LIMIT 1").fetchone()
    if not row:
        return None
    db.execute("DELETE FROM fila_mediadores WHERE user_id = ?", (row[0],))
    db.commit()
    return {"id": row[0], "nome": row[1]}

@bot.tree.command(name="entrar_fila_mediador", description="Entrar na fila de mediadores de plantão")
async def entrar_fila_mediador(interaction: discord.Interaction):
    if db.execute("SELECT 1 FROM fila_mediadores WHERE user_id = ?", (interaction.user.id,)).fetchone():
        return await interaction.response.send_message("Você já está na fila de mediadores!", ephemeral=True)
    db.execute("INSERT INTO fila_mediadores VALUES (?, ?)", (interaction.user.id, interaction.user.display_name))
    db.commit()
    await interaction.response.send_message("✅ Você entrou na fila de mediadores! Quando uma partida encher, você será chamado automaticamente.", ephemeral=True)

@bot.tree.command(name="sair_fila_mediador", description="Sair da fila de mediadores")
async def sair_fila_mediador(interaction: discord.Interaction):
    db.execute("DELETE FROM fila_mediadores WHERE user_id = ?", (interaction.user.id,))
    db.commit()
    await interaction.response.send_message("Você saiu da fila de mediadores.", ephemeral=True)
@bot.tree.command(name="vencedor", description="Definir o vencedor da partida")
async def vencedor(interaction: discord.Interaction, jogador: discord.Member):
    if "partida-" not in interaction.channel.name:
        await interaction.response.send_message("❌ Use isso dentro do ticket da partida!", ephemeral=True)
        return
    await interaction.response.send_message(f"🏆 **VENCEDOR:** {jogador.mention}\nParabéns! 👑")

@bot.tree.command(name="perdedor", description="Definir o perdedor da partida")
async def perdedor(interaction: discord.Interaction, jogador: discord.Member):
    if "partida-" not in interaction.channel.name:
        await interaction.response.send_message("❌ Use isso dentro do ticket da partida!", ephemeral=True)
        return
    await interaction.response.send_message(f"💔 **PERDEDOR:** {jogador.mention}\nBoa, na próxima você ganha!")

@bot.tree.command(name="empate", description="Definir que a partida deu empate")
async def empate(interaction: discord.Interaction):
    if "partida-" not in interaction.channel.name:
        await interaction.response.send_message("❌ Use isso dentro do ticket da partida!", ephemeral=True)
        return
    await interaction.response.send_message(f"🤝 **EMPATE!**\nNinguém ganhou, ninguém perdeu. Jogo equilibrado!")

@bot.tree.command(name="finalizar", description="Finalizar e fechar o ticket da partida")
async def finalizar(interaction: discord.Interaction):
    if "partida-" not in interaction.channel.name:
        await interaction.response.send_message("❌ Use isso dentro do ticket da partida!", ephemeral=True)
        return
    await interaction.response.send_message("✅ Partida finalizada! Fechando ticket em 5 segundos...")
    await asyncio.sleep(5)
    await interaction.channel.delete()

@bot.event
async def on_ready():
    for guild in bot.guilds:
        convites_antes[guild.id] = await guild.invites()

@bot.event
async def on_invite_create(invite):
    guild = invite.guild
    convites_antes[guild.id] = await guild.invites()

@bot.event
async def on_invite_delete(invite):
    guild = invite.guild
    convites_antes[guild.id] = await guild.invites()

@bot.event
async def on_member_join(member):
    guild = member.guild
    convites_depois = await guild.invites()
    convites_antigos = convites_antes.get(guild.id, [])

    convidou = None
    for convite_novo in convites_depois:
        for convite_velho in convites_antigos:
            if convite_novo.code == convite_velho.code:
                if convite_novo.uses > convite_velho.uses:
                    convidou = convite_novo.inviter
                    break

    convites_antes[guild.id] = convites_depois

    canal = guild.get_channel(CANAL_LOGS_CONVITE)
    if canal:
        if convidou:
            await canal.send(f"👋 **{member.mention}** entrou no servidor!\n📩 **Convidado por:** {convidou.mention} (`{convidou}`)")
        else:
            await canal.send(f"👋 **{member.mention}** entrou no servidor!\n📩 **Convidado por:** Não consegui identificar (link vanity / convite direto)")

# --- SÓ A PARTE DOS LOGS, COLA NO SEU CÓDIGO ---

LOGS = {
    "ticket": "log-ticket",
    "criadas": "log-criadas",
    "filas": "log-filas",
    "black": "log-black",
    "confirmadas": "log-confirmadas",
    "iniciadas": "log-iniciadas",
    "recusada": "log-recusada",
    "finalizadas": "logs-finalizadas",
    "coins": "logs-conis",
}

async def send_log(guild, tipo, embed):
    # Pega o canal salvo ou procura pelo nome
    config = load_config()
    guild_id = str(guild.id)
    canal_id = config.get(guild_id, {}).get(tipo)
    canal = guild.get_channel(canal_id) if canal_id else None
    if not canal:
        canal = discord.utils.get(guild.text_channels, name=LOGS.get(tipo, ""))
    if canal:
        await canal.send(embed=embed)

@bot.tree.command(name="setup-logs", description="Configura os 9 logs de uma vez")
async def setup_logs(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Só admin!", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    config = load_config()
    config[str(guild.id)] = {}
    msg = []
    for tipo, nome in LOGS.items():
        canal = discord.utils.get(guild.text_channels, name=nome)
        if canal:
            config[str(guild.id)][tipo] = canal.id
            msg.append(f"✅ {tipo} → {canal.mention}")
        else:
            msg.append(f"❌ {tipo} → #{nome} não achado")
    save_config(config)
    await interaction.followup.send("\n".join(msg), ephemeral=True)

@bot.tree.command(name="setlog", description="Troca o canal de um log")
@app_commands.describe(tipo="Qual log", canal="Novo canal")
@app_commands.choices(tipo=[
    app_commands.Choice(name="Ticket", value="ticket"),
    app_commands.Choice(name="Criadas", value="criadas"),
    app_commands.Choice(name="Filas", value="filas"),
    app_commands.Choice(name="Black", value="black"),
    app_commands.Choice(name="Confirmadas", value="confirmadas"),
    app_commands.Choice(name="Iniciadas", value="iniciadas"),
    app_commands.Choice(name="Recusada", value="recusada"),
    app_commands.Choice(name="Finalizadas", value="finalizadas"),
    app_commands.Choice(name="Coins", value="coins"),
])
async def setlog(interaction: discord.Interaction, tipo: str, canal: discord.TextChannel):
    config = load_config()
    config.setdefault(str(interaction.guild.id), {})[tipo] = canal.id
    save_config(config)
    await interaction.response.send_message(f"✅ Log **{tipo}** agora vai para {canal.mention}", ephemeral=True)

# Mapeamento: modo -> canal certo
CANAIS_POR_MODO = {
    "1v1": "1v1-emu",
    "1v1-emu": "1v1-emu",
    "2v2": "2v2-emu",
    "4v4": "4v4-emu",
    "x1": "1v1-emu",
}

# Preços só como nome da fila, sem cobrar nada
PRECOS = [1, 3, 5, 10, 25, 30, 50, 75, 100]

filas = {}

def processar_comando(comando: str):
    comando = comando.lower().strip()
    partes = comando.split()

    # Exemplo: !criar 1v1
    if len(partes) == 2 and partes[0] == "!criar":
        modo = partes[1]

        if modo not in CANAIS_POR_MODO:
            return f"Modo '{modo}' não existe. Modos: {list(CANAIS_POR_MODO.keys())}"

        canal = CANAIS_POR_MODO[modo]

        filas.clear()
        for preco in PRECOS:
            nome = f"{modo}-{preco}"
            filas[nome] = {
                "modo": modo,
                "canal": canal,
                "preco_nome": preco,
            }

        return f"Feito! 9 filas de {modo} criadas e mandadas pro canal #{canal}"

    if comando == "!ver":
        if not filas:
            return "Nenhuma fila criada."
        texto = ""
        for nome, d in filas.items():
            texto += f"{nome} -> modo {d['modo']} | canal #{d['canal']}\n"
        return texto

    return "Use: !criar 1v1  ou  !criar 2v2"

print(processar_comando("!criar 1v1"))
print(processar_comando("!ver"))

bot.run(TOKEN)
