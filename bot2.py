import os
import re
import io
import time
import random
import sqlite3
import asyncio
from dataclasses import dataclass
from typing import Optional, Dict, List, Set, Tuple

import discord
from discord.ext import commands
from discord import app_commands

# ======================
# إعداداتك (IDs)
# ======================
GAMES_CHANNEL_ID = 1475127082219602003

ROLE_START_GAMES_ID = 1471958610526343188          # يبدأ الألعاب (+)
ROLE_POINTS_SLASH_ADMIN_ID = 1466102368356798801    # أوامر نقاط سلاش (إدارة)

# Sticker
STICKER_SELECT_ID = 1475114710054473850

# Emojis (Custom from server)
EMOJI_SIREN_ID = 1458216928194597050      # صافرة
EMOJI_ANNOUNCE_ID = 1458217482845159456   # مكبر صوت اعلان
EMOJI_ALERT_ID = 1458224655570829455      # !
EMOJI_DANGER_ID = 1468333162147873015     # خطر
EMOJI_OK_ID = 1458224992180502670         # ✔️ من السيرفر
EMOJI_ERR_ID = 1458224793756373012        # ❌ من السيرفر

# أوقات
JOIN_SECONDS = 30
ROULETTE_TURN_SECONDS = 20
HIDE_SECONDS = 30
DETECTIVE_IDLE_SECONDS = 30
DETECTIVE_MAX_PICKS = 13
SPEED_COUNTDOWN = 10
SPEED_ROUND_SECONDS = 25
RIDDLE_TIMEOUT = 60

# شرط اللاعبين
MIN_PLAYERS_ROULETTE = 5  # فوق 4
MIN_PLAYERS_CHAIRS = 5    # فوق 4

# ======================
# أدوات مساعدة
# ======================
def has_role(member: discord.Member, role_id: int) -> bool:
    return any(r.id == role_id for r in getattr(member, "roles", []))

def normalize_ar(text: str) -> str:
    t = text.strip()
    t = re.sub(r"\s+", " ", t)
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    return t

def get_custom_emoji(guild: Optional[discord.Guild], emoji_id: int, fallback: str = "") -> str:
    """يرجع الإيموجي المخصص بصيغة <...> إذا كان موجود في كاش السيرفر."""
    if guild:
        for e in guild.emojis:
            if e.id == emoji_id:
                return str(e)
    return fallback

# ======================
# قاعدة بيانات النقاط (SQLite)
# ======================
class PointsDB:
    def __init__(self, path: str = "points.db"):
        self.path = path
        self._init()

    def _conn(self):
        return sqlite3.connect(self.path)

    def _init(self):
        with self._conn() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS points (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    points INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (guild_id, user_id)
                )
                """
            )
            con.commit()

    def get_points(self, guild_id: int, user_id: int) -> int:
        with self._conn() as con:
            cur = con.execute(
                "SELECT points FROM points WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0

    def add_points(self, guild_id: int, user_id: int, delta: int) -> int:
        with self._conn() as con:
            cur = con.execute(
                "SELECT points FROM points WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            )
            row = cur.fetchone()
            if row:
                new_val = max(0, int(row[0]) + delta)
                con.execute(
                    "UPDATE points SET points=? WHERE guild_id=? AND user_id=?",
                    (new_val, guild_id, user_id),
                )
            else:
                new_val = max(0, delta)
                con.execute(
                    "INSERT INTO points(guild_id, user_id, points) VALUES(?,?,?)",
                    (guild_id, user_id, new_val),
                )
            con.commit()
            return new_val

    def reset_guild(self, guild_id: int):
        with self._conn() as con:
            con.execute("DELETE FROM points WHERE guild_id=?", (guild_id,))
            con.commit()

    def top(self, guild_id: int, limit: int = 10) -> List[Tuple[int, int]]:
        with self._conn() as con:
            cur = con.execute(
                "SELECT user_id, points FROM points WHERE guild_id=? ORDER BY points DESC LIMIT ?",
                (guild_id, limit),
            )
            return [(int(r[0]), int(r[1])) for r in cur.fetchall()]

points_db = PointsDB()

# ======================
# ألغاز (30 متوسط)
# ======================
RIDDLES = [
    ("شيء يمشي بلا قدمين ويبكي بلا عينين؟", "السحاب"),
    ("ما هو الشيء الذي إذا أخذت منه كبر؟", "الحفرة"),
    ("له أسنان ولا يعض؟", "المشط"),
    ("يكتب ولا يقرأ؟", "القلم"),
    ("يمشي ويقف وليس له أرجل؟", "الساعة"),
    ("إذا دخل الماء لا يبتل؟", "الضوء"),
    ("يجري ولا يتعب؟", "الماء"),
    ("له مفاتيح ولا يفتح أقفال؟", "البيانو"),
    ("إذا كسرته لا يعود؟", "الوعد"),
    ("يحمل الناس ولا يمشي؟", "السيارة"),
    ("له عين ولا يرى؟", "الإبرة"),
    ("يراك ولا تراه؟", "المرآة"),
    ("كلما أخذت منه صغر؟", "الوقت"),
    ("يولد كبيرا ويموت صغيرا؟", "الشمعة"),
    ("إذا سقط لا ينكسر؟", "الظل"),
    ("يتكلم كل لغات العالم؟", "الصدى"),
    ("ما هو الشيء الذي له رقبة بلا رأس؟", "القميص"),
    ("يكسوك وهو عار؟", "الإبرة"),
    ("يكون أخضر في الأرض وأسود في السوق وأحمر في البيت؟", "الشاي"),
    ("إذا ذكرته اختفى؟", "الصمت"),
    ("لا يمشي إلا بالضرب؟", "المسمار"),
    ("يسمع بلا أذن ويتكلم بلا لسان؟", "الهاتف"),
    ("ما هو الشيء الذي يدخل ولا يخرج؟", "آخر نفس"),
    ("ما هو الشيء الذي إذا وضعته في الثلاجة لا يبرد؟", "الفلفل الحار"),
    ("ما هو الشيء الذي ينام ولا يستيقظ؟", "الميت"),
    ("ما هو الشيء الذي إذا مشى ترك أثره؟", "القلم"),
    ("ما هو الشيء الذي له ذراعان بلا يدين؟", "الساعة"),
    ("ما هو الشيء الذي يقرصك بلا يدين؟", "البرد"),
    ("ما هو الشيء الذي له باب ولا يفتح؟", "الكتاب"),
    ("ما هو الشيء الذي تراه في الليل ثلاث مرات وفي النهار مرة واحدة؟", "ل"),
]

# ======================
# نصوص لعبة السرعة (عربي صعب بدون تشكيل)
# ======================
SPEED_TEXTS = [
    "استقلالية استراتيجية استثنائية",
    "المسؤولية الاجتماعية ضرورة حضارية",
    "التنظيم الدقيق يختصر الوقت والجهد",
    "الاستمرارية تصنع الفرق في النتائج",
    "الاحترافية تبدأ من التفاصيل الصغيرة",
    "التركيز العالي يقلل نسبة الاخطاء",
    "التعاون المتوازن يرفع مستوى الفريق",
    "الانضباط الذاتي سر النجاح الدائم",
    "الشفافية تبني الثقة بسرعة",
    "التخطيط السليم يمنع الارتباك",
]

# ======================
# توليد صورة للنص (Pillow + دعم عربي اختياري)
# ======================
def make_text_image_ar(text: str) -> discord.File:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore

    try:
        import arabic_reshaper  # type: ignore
        from bidi.algorithm import get_display  # type: ignore
        reshaped = arabic_reshaper.reshape(text)
        display_text = get_display(reshaped)
    except Exception:
        display_text = text

    W, H = 1100, 380
    img = Image.new("RGB", (W, H), (20, 20, 20))
    draw = ImageDraw.Draw(img)

    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    ]
    font = None
    for p in font_paths:
        try:
            font = ImageFont.truetype(p, 58)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    max_width = W - 100
    words = display_text.split(" ")
    lines = []
    cur = ""
    for w in words:
        test = (cur + " " + w).strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)

    y = 80
    for line in lines[:3]:
        draw.text((50, y), line, font=font, fill=(245, 245, 245))
        y += 80

    draw.rectangle([25, 25, W - 25, H - 25], outline=(90, 90, 90), width=3)

    bio = io.BytesIO()
    img.save(bio, format="PNG")
    bio.seek(0)
    return discord.File(fp=bio, filename="speed.png")

# ======================
# حالات الألعاب
# ======================
@dataclass
class RouletteState:
    channel_id: int
    host_user_id: int
    active: Set[int]
    eliminated: Set[int]
    revive_used: bool
    running: bool
    current_turn_user_id: Optional[int]
    turn_deadline: float

@dataclass
class RiddleState:
    channel_id: int
    answer: str
    running: bool
    deadline: float

@dataclass
class SpeedState:
    channel_id: int
    target: str
    running: bool
    deadline: float

@dataclass
class HideState:
    channel_id: int
    host_user_id: int
    participants: Set[int]
    detective_id: Optional[int]
    hiding_choices: Dict[int, int]   # user_id -> spot(1..16)
    stage: str                       # "join" | "hide" | "search" | "ended"
    hide_deadline: float
    last_detective_action: float
    picks_left: int
    running: bool

@dataclass
class ChairsState:
    channel_id: int
    host_user_id: int
    players: Set[int]
    running: bool
    round_deadline: float
    picks: Dict[int, int]  # user_id -> chair number

roulette_state: Optional[RouletteState] = None
riddle_state: Optional[RiddleState] = None
speed_state: Optional[SpeedState] = None
hide_state: Optional[HideState] = None
chairs_state: Optional[ChairsState] = None

# ======================
# Discord Bot
# ======================
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="+", intents=intents)

async def ensure_in_games_channel(ctx: commands.Context) -> bool:
    if ctx.channel.id != GAMES_CHANNEL_ID:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} هذا الامر يعمل فقط في روم الألعاب <#{GAMES_CHANNEL_ID}>", mention_author=False)
        return False
    return True

async def ensure_can_start_games(ctx: commands.Context) -> bool:
    if not isinstance(ctx.author, discord.Member):
        return False
    if not has_role(ctx.author, ROLE_START_GAMES_ID):
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} ما عندك صلاحية تبدأ الألعاب.", mention_author=False)
        return False
    return True

async def try_send_sticker(channel: discord.abc.Messageable, sticker_id: int):
    try:
        st = await bot.fetch_sticker(sticker_id)
        await channel.send(stickers=[st])
    except Exception:
        pass

def format_names(guild: discord.Guild, ids: List[int]) -> str:
    names = []
    for uid in ids:
        m = guild.get_member(uid)
        names.append(m.mention if m else f"<@{uid}>")
    return ", ".join(names) if names else "—"

# ======================
# Views (Buttons)
# ======================
class JoinView(discord.ui.View):
    def __init__(self, state_ref: str):
        super().__init__(timeout=None)
        self.state_ref = state_ref  # "roulette" | "hide" | "chairs"

    @discord.ui.button(label="دخول", style=discord.ButtonStyle.success)
    async def join_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.channel_id != GAMES_CHANNEL_ID:
            await interaction.response.send_message("هذا الزر يعمل فقط في روم الألعاب.", ephemeral=True)
            return

        global roulette_state, hide_state, chairs_state
        user_id = interaction.user.id

        if self.state_ref == "roulette":
            if not roulette_state or not roulette_state.running:
                await interaction.response.send_message("الروليت غير شغالة.", ephemeral=True)
                return
            roulette_state.active.add(user_id)
            ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
            await interaction.response.send_message(f"{ok} دخلت الروليت.", ephemeral=True)

        elif self.state_ref == "hide":
            if not hide_state or not hide_state.running or hide_state.stage != "join":
                await interaction.response.send_message("الغميضة غير جاهزة للدخول.", ephemeral=True)
                return
            hide_state.participants.add(user_id)
            ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
            await interaction.response.send_message(f"{ok} دخلت الغميضة.", ephemeral=True)

        elif self.state_ref == "chairs":
            if not chairs_state or not chairs_state.running:
                await interaction.response.send_message("الكراسي غير شغالة.", ephemeral=True)
                return
            chairs_state.players.add(user_id)
            ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
            await interaction.response.send_message(f"{ok} دخلت الكراسي.", ephemeral=True)

        else:
            await interaction.response.send_message("خطأ.", ephemeral=True)

class HidePickView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        for i in range(1, 17):
            self.add_item(HideSpotButton(i))

class HideSpotButton(discord.ui.Button):
    def __init__(self, spot: int):
        super().__init__(label=str(spot), style=discord.ButtonStyle.secondary)
        self.spot = spot

    async def callback(self, interaction: discord.Interaction):
        global hide_state
        if interaction.channel_id != GAMES_CHANNEL_ID:
            await interaction.response.send_message("هذا يعمل فقط في روم الألعاب.", ephemeral=True)
            return
        if not hide_state or not hide_state.running or hide_state.stage != "hide":
            await interaction.response.send_message("مرحلة الاختباء غير شغالة.", ephemeral=True)
            return
        if hide_state.detective_id is None:
            await interaction.response.send_message("لا يوجد محقق.", ephemeral=True)
            return
        if interaction.user.id == hide_state.detective_id:
            await interaction.response.send_message("المحقق ما يختبئ.", ephemeral=True)
            return

        hide_state.hiding_choices[interaction.user.id] = self.spot
        ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
        await interaction.response.send_message(f"{ok} تم الاختباء في الزر {self.spot}.", ephemeral=True)

class DetectiveSearchView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        for i in range(1, 17):
            self.add_item(SearchSpotButton(i))

class SearchSpotButton(discord.ui.Button):
    def __init__(self, spot: int):
        super().__init__(label=str(spot), style=discord.ButtonStyle.primary)
        self.spot = spot

    async def callback(self, interaction: discord.Interaction):
        global hide_state
        if interaction.channel_id != GAMES_CHANNEL_ID:
            await interaction.response.send_message("هذا يعمل فقط في روم الألعاب.", ephemeral=True)
            return
        if not hide_state or not hide_state.running or hide_state.stage != "search":
            await interaction.response.send_message("مرحلة البحث غير شغالة.", ephemeral=True)
            return
        if hide_state.detective_id != interaction.user.id:
            await interaction.response.send_message("هذا الزر للمحقق فقط.", ephemeral=True)
            return

        hide_state.last_detective_action = time.time()

        if hide_state.picks_left <= 0:
            await interaction.response.send_message("خلصت محاولاتك.", ephemeral=True)
            return

        hide_state.picks_left -= 1

        found = [uid for uid, s in list(hide_state.hiding_choices.items()) if s == self.spot]
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("خطأ.", ephemeral=True)
            return

        alert = get_custom_emoji(guild, EMOJI_ALERT_ID, "❗")
        danger = get_custom_emoji(guild, EMOJI_DANGER_ID, "⚠️")
        ok = get_custom_emoji(guild, EMOJI_OK_ID, "✅")

        if not found:
            await interaction.response.send_message(f"{alert} الزر {self.spot}: ما فيه احد.", ephemeral=False)
        else:
            names = format_names(guild, found)
            await interaction.response.send_message(f"{danger} الزر {self.spot}: موجودين -> {names}", ephemeral=False)
            # يمسكون/ينكشفون (نحذفهم من قائمة المختبئين)
            for uid in found:
                hide_state.hiding_choices.pop(uid, None)

        if len(hide_state.hiding_choices) == 0:
            await interaction.channel.send(f"{ok} المحقق فاز! كشف كل المختبئين. 🕵️‍♂️")
            hide_state.running = False
            hide_state.stage = "ended"
            return

        if hide_state.picks_left <= 0:
            remaining = list(hide_state.hiding_choices.keys())
            names = format_names(guild, remaining)
            await interaction.channel.send(f"{ok} المختبئين فازوا! باقي مختبئين: {names}")
            hide_state.running = False
            hide_state.stage = "ended"
            return

# --- Chairs View
class ChairsPickView(discord.ui.View):
    def __init__(self, chairs_count: int):
        super().__init__(timeout=None)
        for i in range(1, chairs_count + 1):
            self.add_item(ChairButton(i))

class ChairButton(discord.ui.Button):
    def __init__(self, chair_num: int):
        super().__init__(label=str(chair_num), style=discord.ButtonStyle.secondary)
        self.chair_num = chair_num

    async def callback(self, interaction: discord.Interaction):
        global chairs_state
        if interaction.channel_id != GAMES_CHANNEL_ID:
            await interaction.response.send_message("هذا يعمل فقط في روم الألعاب.", ephemeral=True)
            return
        if not chairs_state or not chairs_state.running:
            await interaction.response.send_message("الكراسي غير شغالة.", ephemeral=True)
            return
        if interaction.user.id not in chairs_state.players:
            await interaction.response.send_message("أنت مو داخل اللعبة.", ephemeral=True)
            return

        chairs_state.picks[interaction.user.id] = self.chair_num
        ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
        await interaction.response.send_message(f"{ok} اخترت كرسي رقم {self.chair_num}.", ephemeral=True)

# ======================
# أوامر الألعاب (+)
# ======================
@bot.command(name="روليت")
async def cmd_roulette(ctx: commands.Context):
    global roulette_state
    if not await ensure_in_games_channel(ctx):
        return
    if not await ensure_can_start_games(ctx):
        return
    if roulette_state and roulette_state.running:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} في روليت شغالة.", mention_author=False)
        return

    roulette_state = RouletteState(
        channel_id=ctx.channel.id,
        host_user_id=ctx.author.id,
        active=set(),
        eliminated=set(),
        revive_used=False,
        running=True,
        current_turn_user_id=None,
        turn_deadline=0.0
    )

    announce = get_custom_emoji(ctx.guild, EMOJI_ANNOUNCE_ID, "📢")
    embed = discord.Embed(
        title=f"{announce} روليت",
        description=f"بنبدأ روليت بعد **{JOIN_SECONDS} ثانية**\nللدخول اضغط زر **دخول** تحت.",
        color=0x2ECC71
    )
    view = JoinView(state_ref="roulette")
    msg = await ctx.send(embed=embed, view=view)

    await asyncio.sleep(JOIN_SECONDS)

    view.stop()
    try:
        await msg.edit(view=None)
    except Exception:
        pass

    if not roulette_state or not roulette_state.running:
        return

    # ✅ شرط 5 لاعبين أو أكثر
    if len(roulette_state.active) < MIN_PLAYERS_ROULETTE:
        roulette_state.running = False
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.send(f"{err} عدد المشاركين غير كافي. لازم **{MIN_PLAYERS_ROULETTE}** لاعبين أو أكثر. تم إلغاء الروليت.")
        return

    siren = get_custom_emoji(ctx.guild, EMOJI_SIREN_ID, "🚨")
    await ctx.send(f"{siren} تم قفل الدخول! عدد المشاركين: **{len(roulette_state.active)}**")

    alert = get_custom_emoji(ctx.guild, EMOJI_ALERT_ID, "❗")
    announce = get_custom_emoji(ctx.guild, EMOJI_ANNOUNCE_ID, "📢")
    danger = get_custom_emoji(ctx.guild, EMOJI_DANGER_ID, "⚠️")
    ok = get_custom_emoji(ctx.guild, EMOJI_OK_ID, "✅")

    while roulette_state.running and len(roulette_state.active) > 1:
        await ctx.send(f"{alert} جاري اختيار لاعب...")
        await try_send_sticker(ctx.channel, STICKER_SELECT_ID)
        await asyncio.sleep(2)

        chosen_id = random.choice(list(roulette_state.active))
        roulette_state.current_turn_user_id = chosen_id
        roulette_state.turn_deadline = time.time() + ROULETTE_TURN_SECONDS

        await ctx.send(
            f"{announce} تم اختيار اللاعب: <@{chosen_id}>\n"
            f"عندك **{ROULETTE_TURN_SECONDS} ثانية** تكتب واحد من:\n"
            f"**+انسحاب**\n**+طرد @عضو**\n**+انعاش @عضو** (مرة وحدة فقط)"
        )

        decided = False
        while time.time() < roulette_state.turn_deadline:
            await asyncio.sleep(0.5)
            if roulette_state.current_turn_user_id is None:
                decided = True
                break

        if roulette_state.current_turn_user_id is not None and not decided:
            roulette_state.active.discard(chosen_id)
            roulette_state.eliminated.add(chosen_id)
            roulette_state.current_turn_user_id = None
            await ctx.send(f"{danger} <@{chosen_id}> ما كتب شيء.. تم طرده من اللعبة!")

    if roulette_state.running and len(roulette_state.active) == 1:
        winner_id = next(iter(roulette_state.active))
        if ctx.guild:
            new_val = points_db.add_points(ctx.guild.id, winner_id, 100)
            await ctx.send(f"{ok} الفائز هو <@{winner_id}> 🏆 حصل على **100 نقطة** (صار عنده {new_val}).")
        else:
            await ctx.send(f"{ok} الفائز هو <@{winner_id}> 🏆")

    roulette_state.running = False
    roulette_state.current_turn_user_id = None

@bot.command(name="انسحاب")
async def cmd_withdraw(ctx: commands.Context):
    global roulette_state
    if not roulette_state or not roulette_state.running:
        return
    if ctx.channel.id != GAMES_CHANNEL_ID:
        return
    if roulette_state.current_turn_user_id != ctx.author.id:
        return

    roulette_state.active.discard(ctx.author.id)
    roulette_state.current_turn_user_id = None
    ok = get_custom_emoji(ctx.guild, EMOJI_OK_ID, "✅")
    await ctx.reply(f"{ok} انسحبت من اللعبة.", mention_author=False)

@bot.command(name="طرد")
async def cmd_kick_from_game(ctx: commands.Context):
    global roulette_state
    if not roulette_state or not roulette_state.running:
        return
    if ctx.channel.id != GAMES_CHANNEL_ID:
        return
    if roulette_state.current_turn_user_id != ctx.author.id:
        return
    if not ctx.message.mentions:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} منشن اللاعب اللي تبي تطرده.", mention_author=False)
        return

    target = ctx.message.mentions[0]
    if target.id not in roulette_state.active:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} هذا اللاعب مو موجود ضمن المشاركين.", mention_author=False)
        return

    roulette_state.active.discard(target.id)
    roulette_state.eliminated.add(target.id)
    roulette_state.current_turn_user_id = None
    danger = get_custom_emoji(ctx.guild, EMOJI_DANGER_ID, "⚠️")
    await ctx.reply(f"{danger} تم طرد {target.mention} من اللعبة.", mention_author=False)

@bot.command(name="انعاش")
async def cmd_revive(ctx: commands.Context):
    global roulette_state
    if not roulette_state or not roulette_state.running:
        return
    if ctx.channel.id != GAMES_CHANNEL_ID:
        return
    if roulette_state.current_turn_user_id != ctx.author.id:
        return

    if roulette_state.revive_used:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} الانعاش مستخدم مسبقًا (مرة وحدة فقط).", mention_author=False)
        roulette_state.current_turn_user_id = None
        return

    if not ctx.message.mentions:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} منشن اللاعب اللي تبي تنعشه.", mention_author=False)
        return

    target = ctx.message.mentions[0]
    if target.id not in roulette_state.eliminated:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} هذا اللاعب مو مطرود من اللعبة.", mention_author=False)
        return

    roulette_state.eliminated.discard(target.id)
    roulette_state.active.add(target.id)
    roulette_state.revive_used = True
    roulette_state.current_turn_user_id = None
    ok = get_custom_emoji(ctx.guild, EMOJI_OK_ID, "✅")
    await ctx.reply(f"{ok} تم إنعاش {target.mention} ورجّعناه للعبة.", mention_author=False)

# ----------------------
# الغميضة (+غميضة)
# ----------------------
@bot.command(name="غميضة")
async def cmd_hide(ctx: commands.Context):
    global hide_state
    if not await ensure_in_games_channel(ctx):
        return
    if not await ensure_can_start_games(ctx):
        return
    if hide_state and hide_state.running:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} في غميضة شغالة.", mention_author=False)
        return

    hide_state = HideState(
        channel_id=ctx.channel.id,
        host_user_id=ctx.author.id,
        participants=set(),
        detective_id=None,
        hiding_choices={},
        stage="join",
        hide_deadline=0.0,
        last_detective_action=time.time(),
        picks_left=DETECTIVE_MAX_PICKS,
        running=True
    )

    announce = get_custom_emoji(ctx.guild, EMOJI_ANNOUNCE_ID, "📢")
    embed = discord.Embed(
        title=f"{announce} غميضة",
        description=f"بنبدأ غميضة بعد **{JOIN_SECONDS} ثانية**\nللدخول اضغط زر **دخول** تحت.",
        color=0x3498DB
    )
    view = JoinView(state_ref="hide")
    msg = await ctx.send(embed=embed, view=view)

    await asyncio.sleep(JOIN_SECONDS)

    view.stop()
    try:
        await msg.edit(view=None)
    except Exception:
        pass

    if not hide_state or not hide_state.running:
        return

    if len(hide_state.participants) < 3:
        hide_state.running = False
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.send(f"{err} عدد المشاركين غير كافي (لازم 3 على الأقل). تم الإلغاء.")
        return

    await run_hide_round(ctx)

async def run_hide_round(ctx: commands.Context):
    global hide_state
    if not hide_state or not hide_state.running:
        return

    alert = get_custom_emoji(ctx.guild, EMOJI_ALERT_ID, "❗")
    announce = get_custom_emoji(ctx.guild, EMOJI_ANNOUNCE_ID, "📢")
    siren = get_custom_emoji(ctx.guild, EMOJI_SIREN_ID, "🚨")
    danger = get_custom_emoji(ctx.guild, EMOJI_DANGER_ID, "⚠️")
    ok = get_custom_emoji(ctx.guild, EMOJI_OK_ID, "✅")

    await ctx.send(f"{alert} جاري اختيار محقق...")
    await asyncio.sleep(2)
    detective_id = random.choice(list(hide_state.participants))
    hide_state.detective_id = detective_id
    await ctx.send(f"{announce} المحقق هو: <@{detective_id}> 🕵️‍♂️")

    hide_state.stage = "hide"
    hide_state.hiding_choices = {}
    hide_state.hide_deadline = time.time() + HIDE_SECONDS

    await ctx.send(
        f"{siren} وقت الاختباء بدأ! عندكم **{HIDE_SECONDS} ثانية** تختبون.\n"
        f"اضغط زر رقم مكانك (1-16).",
        view=HidePickView()
    )

    while time.time() < hide_state.hide_deadline:
        await asyncio.sleep(0.5)

    hiders = [uid for uid in hide_state.participants if uid != hide_state.detective_id]
    for uid in hiders:
        if uid not in hide_state.hiding_choices:
            hide_state.hiding_choices[uid] = random.randint(1, 16)

    hide_state.stage = "search"
    hide_state.picks_left = DETECTIVE_MAX_PICKS
    hide_state.last_detective_action = time.time()

    await ctx.send(
        f"{announce} بدأ البحث! المحقق يقدر يختار **{DETECTIVE_MAX_PICKS}** أزرار.\n"
        f"إذا المحقق ما ضغط **{DETECTIVE_IDLE_SECONDS} ثانية** بيتغير تلقائيًا.",
        view=DetectiveSearchView()
    )

    while hide_state.running and hide_state.stage == "search":
        await asyncio.sleep(1)
        if time.time() - hide_state.last_detective_action >= DETECTIVE_IDLE_SECONDS:
            await ctx.send(f"{danger} المحقق تأخر.. بنختار محقق جديد ونعيد الجولة!")
            await asyncio.sleep(2)
            await run_hide_round(ctx)
            return

# ----------------------
# أسرع واحد يكتب (+سرعة) — بدون نقاط
# ----------------------
@bot.command(name="سرعة")
async def cmd_speed(ctx: commands.Context):
    global speed_state
    if not await ensure_in_games_channel(ctx):
        return
    if not await ensure_can_start_games(ctx):
        return
    if speed_state and speed_state.running:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} في لعبة سرعة شغالة.", mention_author=False)
        return

    announce = get_custom_emoji(ctx.guild, EMOJI_ANNOUNCE_ID, "📢")
    await ctx.send(f"{announce} بنبدأ أسرع واحد يكتب بعد {SPEED_COUNTDOWN} ثواني! جهزوا نفسكم...")
    await asyncio.sleep(SPEED_COUNTDOWN)

    target = random.choice(SPEED_TEXTS)
    speed_state = SpeedState(
        channel_id=ctx.channel.id,
        target=target,
        running=True,
        deadline=time.time() + SPEED_ROUND_SECONDS
    )

    try:
        img_file = make_text_image_ar(target)
        embed = discord.Embed(
            title="⚡ أسرع واحد يكتب (عربي بدون تشكيل)",
            description=f"اكتبوا النص الموجود في الصورة **بالضبط**.\nالوقت: **{SPEED_ROUND_SECONDS} ثانية**",
            color=0xF1C40F
        )
        embed.set_image(url="attachment://speed.png")
        await ctx.send(embed=embed, file=img_file)
    except Exception:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.send(f"{err} ما قدرت أصنع الصورة (تأكد Pillow + الخط).")
        speed_state.running = False
        return

    while speed_state and speed_state.running and time.time() < speed_state.deadline:
        await asyncio.sleep(0.5)

    if speed_state and speed_state.running:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.send(f"{err} انتهى الوقت! ما في فائز.")
        speed_state.running = False

# ----------------------
# لغز (+لغز)
# ----------------------
@bot.command(name="لغز")
async def cmd_riddle(ctx: commands.Context):
    global riddle_state
    if not await ensure_in_games_channel(ctx):
        return
    if not await ensure_can_start_games(ctx):
        return
    if riddle_state and riddle_state.running:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} في لغز شغال.", mention_author=False)
        return

    q, a = random.choice(RIDDLES)
    riddle_state = RiddleState(
        channel_id=ctx.channel.id,
        answer=a,
        running=True,
        deadline=time.time() + RIDDLE_TIMEOUT
    )

    embed = discord.Embed(
        title="🧩 لغز",
        description=f"**{q}**\n\nاول واحد يجاوب صح يفوز.\nالوقت: **{RIDDLE_TIMEOUT} ثانية**",
        color=0x9B59B6
    )
    await ctx.send(embed=embed)

    while riddle_state and riddle_state.running and time.time() < riddle_state.deadline:
        await asyncio.sleep(0.5)

    if riddle_state and riddle_state.running:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.send(f"{err} انتهى الوقت! الجواب: **{riddle_state.answer}**")
        riddle_state.running = False

# ----------------------
# الكراسي (+كراسي) ✅ شرط 5 لاعبين أو أكثر + فائز 100 نقطة
# ----------------------
@bot.command(name="كراسي")
async def cmd_chairs(ctx: commands.Context):
    global chairs_state
    if not await ensure_in_games_channel(ctx):
        return
    if not await ensure_can_start_games(ctx):
        return
    if chairs_state and chairs_state.running:
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.reply(f"{err} في كراسي شغالة.", mention_author=False)
        return

    chairs_state = ChairsState(
        channel_id=ctx.channel.id,
        host_user_id=ctx.author.id,
        players=set(),
        running=True,
        round_deadline=0.0,
        picks={}
    )

    announce = get_custom_emoji(ctx.guild, EMOJI_ANNOUNCE_ID, "📢")
    embed = discord.Embed(
        title=f"{announce} لعبة الكراسي",
        description=f"بنبدأ كراسي بعد **{JOIN_SECONDS} ثانية**\nللدخول اضغط زر **دخول** تحت.",
        color=0xE67E22
    )
    view = JoinView(state_ref="chairs")
    msg = await ctx.send(embed=embed, view=view)

    await asyncio.sleep(JOIN_SECONDS)

    view.stop()
    try:
        await msg.edit(view=None)
    except Exception:
        pass

    if not chairs_state or not chairs_state.running:
        return

    if len(chairs_state.players) < MIN_PLAYERS_CHAIRS:
        chairs_state.running = False
        err = get_custom_emoji(ctx.guild, EMOJI_ERR_ID, "❌")
        await ctx.send(f"{err} عدد المشاركين غير كافي. لازم **{MIN_PLAYERS_CHAIRS}** لاعبين أو أكثر. تم إلغاء الكراسي.")
        return

    siren = get_custom_emoji(ctx.guild, EMOJI_SIREN_ID, "🚨")
    danger = get_custom_emoji(ctx.guild, EMOJI_DANGER_ID, "⚠️")
    ok = get_custom_emoji(ctx.guild, EMOJI_OK_ID, "✅")
    await ctx.send(f"{siren} تم قفل الدخول! عدد المشاركين: **{len(chairs_state.players)}**")

    round_time = 12  # مدة اختيار كرسي في كل جولة
    while chairs_state.running and len(chairs_state.players) > 1:
        n = len(chairs_state.players)
        chairs_count = n - 1
        chairs_state.picks = {}
        chairs_state.round_deadline = time.time() + round_time

        await ctx.send(
            f"{announce} جولة جديدة!\n"
            f"عدد اللاعبين: **{n}** | عدد الكراسي: **{chairs_count}**\n"
            f"اختاروا كرسي بسرعة (عندكم {round_time} ثانية).",
            view=ChairsPickView(chairs_count)
        )

        while time.time() < chairs_state.round_deadline:
            await asyncio.sleep(0.5)

        not_picked = [uid for uid in chairs_state.players if uid not in chairs_state.picks]
        loser_id = None

        if not_picked:
            loser_id = random.choice(not_picked)
        else:
            chair_to_users: Dict[int, List[int]] = {}
            for uid, chair in chairs_state.picks.items():
                chair_to_users.setdefault(chair, []).append(uid)
            dup_users = []
            for users in chair_to_users.values():
                if len(users) > 1:
                    dup_users.extend(users)
            loser_id = random.choice(dup_users) if dup_users else random.choice(list(chairs_state.players))

        chairs_state.players.discard(loser_id)
        await ctx.send(f"{danger} تم إخراج <@{loser_id}> من لعبة الكراسي!")
        await asyncio.sleep(1)

    if chairs_state.running and len(chairs_state.players) == 1:
        winner_id = next(iter(chairs_state.players))
        if ctx.guild:
            new_val = points_db.add_points(ctx.guild.id, winner_id, 100)
            await ctx.send(f"{ok} الفائز في الكراسي هو <@{winner_id}> 🏆 حصل على **100 نقطة** (صار عنده {new_val}).")
        else:
            await ctx.send(f"{ok} الفائز في الكراسي هو <@{winner_id}> 🏆")

    chairs_state.running = False

# ----------------------
# إيقاف (+ايقاف)
# ----------------------
@bot.command(name="ايقاف")
async def cmd_stop(ctx: commands.Context):
    global roulette_state, hide_state, speed_state, riddle_state, chairs_state
    if not await ensure_in_games_channel(ctx):
        return
    if not await ensure_can_start_games(ctx):
        return

    stopped_any = False
    if roulette_state and roulette_state.running:
        roulette_state.running = False
        roulette_state.current_turn_user_id = None
        stopped_any = True
    if hide_state and hide_state.running:
        hide_state.running = False
        hide_state.stage = "ended"
        stopped_any = True
    if speed_state and speed_state.running:
        speed_state.running = False
        stopped_any = True
    if riddle_state and riddle_state.running:
        riddle_state.running = False
        stopped_any = True
    if chairs_state and chairs_state.running:
        chairs_state.running = False
        stopped_any = True

    ok = get_custom_emoji(ctx.guild, EMOJI_OK_ID, "✅")
    alert = get_custom_emoji(ctx.guild, EMOJI_ALERT_ID, "❗")
    if stopped_any:
        await ctx.send(f"{ok} تم إيقاف اللعبة الحالية.")
    else:
        await ctx.send(f"{alert} ما في لعبة شغالة.")

# ======================
# التقاط إجابات السرعة/الألغاز
# ======================
@bot.event
async def on_message(message: discord.Message):
    global riddle_state, speed_state
    if message.author.bot:
        return

    if message.channel.id != GAMES_CHANNEL_ID:
        await bot.process_commands(message)
        return

    if riddle_state and riddle_state.running and message.channel.id == riddle_state.channel_id:
        if time.time() <= riddle_state.deadline:
            if normalize_ar(message.content) == normalize_ar(riddle_state.answer):
                ok = get_custom_emoji(message.guild, EMOJI_OK_ID, "✅")
                await message.channel.send(f"{ok} مبروك {message.author.mention}! إجابة صحيحة: **{riddle_state.answer}**")
                riddle_state.running = False

    if speed_state and speed_state.running and message.channel.id == speed_state.channel_id:
        if time.time() <= speed_state.deadline:
            if normalize_ar(message.content) == normalize_ar(speed_state.target):
                ok = get_custom_emoji(message.guild, EMOJI_OK_ID, "✅")
                await message.channel.send(f"{ok} فاز {message.author.mention}! ⚡")
                speed_state.running = False

    await bot.process_commands(message)

# ======================
# Slash Commands للنقاط فقط
# ======================
def slash_admin_only(interaction: discord.Interaction) -> bool:
    if not isinstance(interaction.user, discord.Member):
        return False
    return has_role(interaction.user, ROLE_POINTS_SLASH_ADMIN_ID)

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    try:
        guild_id = os.getenv("GUILD_ID")
        if guild_id:
            guild = discord.Object(id=int(guild_id))
            bot.tree.copy_global_to(guild=guild)
            synced = await bot.tree.sync(guild=guild)
            print(f"Synced (guild): {len(synced)} commands")
        else:
            synced = await bot.tree.sync()
            print(f"Synced (global): {len(synced)} commands")
    except Exception as e:
        print("Sync failed:", e)

@bot.tree.command(name="نقاطي", description="يعرض نقاطك")
async def points_me(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("هذا الأمر يعمل داخل سيرفر فقط.", ephemeral=True)
        return
    pts = points_db.get_points(interaction.guild.id, interaction.user.id)
    ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
    await interaction.response.send_message(f"{ok} نقاطك: **{pts}**", ephemeral=True)

@bot.tree.command(name="توب", description="أفضل 10 بالنقاط")
async def points_top(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("هذا الأمر يعمل داخل سيرفر فقط.", ephemeral=True)
        return
    top10 = points_db.top(interaction.guild.id, 10)
    if not top10:
        await interaction.response.send_message("ما في نقاط مسجلة لحد الآن.", ephemeral=True)
        return

    lines = []
    for i, (uid, pts) in enumerate(top10, start=1):
        lines.append(f"**{i})** <@{uid}> — **{pts}**")
    embed = discord.Embed(title="🏆 التوب 10", description="\n".join(lines), color=0x1ABC9C)
    await interaction.response.send_message(embed=embed, ephemeral=False)

@bot.tree.command(name="اعط", description="(إدارة) إعطاء نقاط لعضو")
@app_commands.describe(عضو="منشن العضو", نقاط="عدد النقاط")
async def points_give(interaction: discord.Interaction, عضو: discord.Member, نقاط: int):
    if interaction.guild is None:
        await interaction.response.send_message("داخل سيرفر فقط.", ephemeral=True)
        return
    if not slash_admin_only(interaction):
        await interaction.response.send_message("ما عندك صلاحية.", ephemeral=True)
        return
    new_val = points_db.add_points(interaction.guild.id, عضو.id, int(نقاط))
    ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
    await interaction.response.send_message(f"{ok} تم إعطاء {عضو.mention} **{نقاط}** نقطة. (صار عنده {new_val})")

@bot.tree.command(name="اسحب", description="(إدارة) سحب نقاط من عضو")
@app_commands.describe(عضو="منشن العضو", نقاط="عدد النقاط")
async def points_take(interaction: discord.Interaction, عضو: discord.Member, نقاط: int):
    if interaction.guild is None:
        await interaction.response.send_message("داخل سيرفر فقط.", ephemeral=True)
        return
    if not slash_admin_only(interaction):
        await interaction.response.send_message("ما عندك صلاحية.", ephemeral=True)
        return
    new_val = points_db.add_points(interaction.guild.id, عضو.id, -abs(int(نقاط)))
    ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
    await interaction.response.send_message(f"{ok} تم سحب **{نقاط}** نقطة من {عضو.mention}. (صار عنده {new_val})")

@bot.tree.command(name="تصفير_النقاط", description="(إدارة) تصفير نقاط السيرفر")
async def points_reset(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("داخل سيرفر فقط.", ephemeral=True)
        return
    if not slash_admin_only(interaction):
        await interaction.response.send_message("ما عندك صلاحية.", ephemeral=True)
        return
    points_db.reset_guild(interaction.guild.id)
    ok = get_custom_emoji(interaction.guild, EMOJI_OK_ID, "✅")
    await interaction.response.send_message(f"{ok} تم تصفير النقاط للجميع.")

# ======================
# تشغيل البوت
# ======================
TOKEN = os.getenv("DISCORD_TOKEN")
if not TOKEN:
    raise RuntimeError("ضع DISCORD_TOKEN في Environment Variables على Railway")

bot.run(TOKEN)