import json
import os
import secrets
import time
import hashlib
import urllib.request
import asyncio
from threading import Thread
import discord
from discord import app_commands
from discord.ext import commands
from flask import Flask, Response, request

# ---- سيرفر ويب صغير عشان Render ما يوقف الخدمة ----
_web = Flask(__name__)


@_web.route("/")
def _home():
    return "Key panel bot is running"



# ============================================================
#                        الإعدادات
# ============================================================
TOKEN = os.environ.get("BOT_TOKEN") or os.environ.get("DISCORD_TOKEN")
if not TOKEN:
    raise RuntimeError("Set BOT_TOKEN in your hosting environment variables.")
OWNER_IDS = {1249081534556803094} | {int(x) for x in os.environ.get("OWNER_IDS", "").replace(" ", "").split(",") if x.isdigit()}
# سيرفرات مسموحة فقط (ايدي السيرفر). لو فاضي ما فيه تقييد
ALLOWED_GUILDS = {int(x) for x in os.environ.get("GUILD_IDS", "").replace(" ", "").split(",") if x.isdigit()}
BUYER_ROLE_ID = int(os.environ.get("BUYER_ROLE_ID", "1575890824439271465"))   # Buyer Role (manual)
PROJECT_NAME = os.environ.get("PROJECT_NAME", "KAMI HUB")  # اسم المشروع
# النص اللي يستلمه المشتري عند الضغط على Get Script (رابط التحميل أو اللودر حقك)
SCRIPT_TEXT = os.environ.get("SCRIPT_TEXT", "ضع هنا رابط أو لودر المشروع (متغير SCRIPT_TEXT).")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")   # رابط خدمة Render مثل https://xxx.onrender.com
SCRIPT_FILE = os.environ.get("SCRIPT_FILE", "protected_script.lua")  # ملف السكربت الحقيقي (يبقى على السيرفر فقط)
RESET_COOLDOWN = 24 * 3600  # كل كم ثانية يقدر المشتري يعمل Reset

DATA_FILE = os.environ.get("DATA_FILE", "keys_data.json")
HWID_WEBHOOK_URL = os.environ.get("HWID_WEBHOOK_URL", "").strip()
BLUE, GREEN, RED = 0x5865F2, 0x57F287, 0xED4245

# ============================================================
#                        التخزين
# ============================================================


def load():
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    d.setdefault("keys", {})   # key -> {"days": int, "used_by": uid|None}
    d.setdefault("users", {})  # uid -> {"key","redeemed","expires","resets","last_reset"}
    return d


DATA = load()


def save():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(DATA, f, ensure_ascii=False)
def send_hwid_log(event, license_key, user_id, hwid=None):
    if not HWID_WEBHOOK_URL:
        return

    fingerprint = (
        hashlib.sha256(hwid.encode()).hexdigest()[:16]
        if hwid else "غير مربوط"
    )

    payload = {
        "embeds": [{
            "title": "KAMI HUB | HWID LOG",
            "color": 5793266,
            "fields": [
                {"name": "Event", "value": str(event)},
                {"name": "License", "value": "****" + str(license_key)[-4:]},
                {"name": "User ID", "value": str(user_id)},
                {"name": "Device Fingerprint", "value": fingerprint}
            ]
        }]
    }

    try:
        req = urllib.request.Request(
            HWID_WEBHOOK_URL,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status
    except Exception as e:
        print("Webhook Error:", repr(e))
def is_owner(user):
    return user.id in OWNER_IDS or (
        isinstance(user, discord.Member) and user.guild_permissions.administrator
    )


def active_license(uid):
    u = DATA["users"].get(str(uid))
    if not u:
        return None
    if u["expires"] and u["expires"] < time.time():
        return None
    return u


def fmt_expiry(u):
    return "مدى الحياة ♾️" if not u["expires"] else "<t:" + str(int(u["expires"])) + ":R>"


# Buyer Role is managed manually by server staff.


# ============================================================
#     التحقق من الجهاز وتسليم السكربت (يشتغل من اللودر)
# ============================================================
def script_body():
    try:
        with open(SCRIPT_FILE, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return None


@_web.route("/script")
def serve_script():
    key = (request.args.get("key") or "").strip().upper()
    hwid = (request.args.get("hwid") or "").strip()
    if len(hwid) < 8 or len(hwid) > 128 or not hwid.replace("-", "").isalnum():
        return Response('warn("[license] invalid device id")', 400, mimetype="text/plain")
    info = DATA["keys"].get(key)
    if not info or not info.get("used_by"):
        return Response('warn("[license] invalid key")', 403, mimetype="text/plain")
    u = DATA["users"].get(str(info["used_by"]))
    if not u or u.get("key") != key:
        return Response('warn("[license] invalid key")', 403, mimetype="text/plain")
    if u["expires"] and u["expires"] < time.time():
        return Response('warn("[license] key expired")', 403, mimetype="text/plain")
    bound = u.get("hwid")
    if not bound:
        u["hwid"] = hwid       # أول جهاز يستخدمه يتسجّل
        save()
        send_hwid_log("HWID_REGISTERED", key, info["used_by"], hwid)
    elif bound != hwid:
        send_hwid_log("HWID_MISMATCH", key, info["used_by"], hwid)
        return Response('warn("[license] this key is locked to another device")', 403, mimetype="text/plain")
    body = script_body()
    if body is None:
        return Response('warn("[license] script not available yet")', 503, mimetype="text/plain")
    return Response(body, mimetype="text/plain")


LOADER_LUA = '''local BASE = "__BASE__"
local env = (getgenv and getgenv()) or _G
local key = env.script_key or script_key
if type(key) ~= "string" or key == "" then
    warn("[KAMI HUB] script_key is missing. Put it before the loadstring line.")
    return
end
local okId, hwid = pcall(function()
    return game:GetService("RbxAnalyticsService"):GetClientId()
end)
if not okId or not hwid then
    warn("[KAMI HUB] could not read device id (executor not supported)")
    return
end
local okGet, body = pcall(function()
    return game:HttpGet(BASE .. "/script?key=" .. key .. "&hwid=" .. hwid)
end)
if not okGet then
    warn("[KAMI HUB] server error: " .. tostring(body))
    return
end
local fn, err = loadstring(body)
if not fn then
    warn("[KAMI HUB] " .. tostring(#body < 200 and body or err))
    return
end
fn()
'''


@_web.route("/loader")
def serve_loader():
    base = PUBLIC_URL or request.url_root.rstrip("/").replace("http://", "https://")
    return Response(LOADER_LUA.replace("__BASE__", base), mimetype="text/plain")


def loader_line(key):
    base = PUBLIC_URL or "https://YOUR-SERVICE.onrender.com"
    return 'script_key="' + key + '";\nloadstring(game:HttpGet("' + base + '/loader"))()'


async def notify_owners(text):
    for oid in OWNER_IDS:
        try:
            user = await bot.fetch_user(oid)
            await user.send(text)
        except Exception as e:
            print("تعذر إرسال إشعار للأونر:", repr(e))


# ============================================================
#                        الواجهة
# ============================================================
class RedeemModal(discord.ui.Modal, title="تفعيل المفتاح"):
    key = discord.ui.TextInput(label="المفتاح", placeholder="XXXX-XXXX-XXXX", min_length=6, max_length=40)

    async def on_submit(self, interaction: discord.Interaction):
        k = self.key.value.strip().upper()
        info = DATA["keys"].get(k)
        if info is None:
            await interaction.response.send_message("❌ المفتاح غير صحيح.", ephemeral=True)
            return
        if info["used_by"]:
            await interaction.response.send_message("❌ هذا المفتاح مستخدم من قبل.", ephemeral=True)
            return
        if active_license(interaction.user.id):
            await interaction.response.send_message("⚠️ عندك ترخيص فعّال بالفعل.", ephemeral=True)
            return
        now = time.time()
        info["used_by"] = interaction.user.id
        DATA["users"][str(interaction.user.id)] = {
            "key": k,
            "redeemed": now,
            "expires": (now + info["days"] * 86400) if info["days"] else 0,
            "resets": 0,
            "last_reset": 0,
        }
        save()
        await interaction.response.send_message(
            "✅ تم تفعيل المفتاح! اضغط **Get Script** لاستلام المشروع.\n"
            "رتبة Buyer تُضاف يدوياً من إدارة السيرفر / Buyer Role is assigned manually.",
            ephemeral=True,
        )


class PanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Redeem Key", emoji="🔑", style=discord.ButtonStyle.success, custom_id="kp:redeem", row=0)
    async def redeem(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RedeemModal())

    @discord.ui.button(label="Get Script", emoji="📜", style=discord.ButtonStyle.primary, custom_id="kp:script", row=0)
    async def get_script(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not active_license(interaction.user.id):
            await interaction.response.send_message("🔒 ما عندك ترخيص فعّال. فعّل مفتاحك أول.", ephemeral=True)
            return
        u = active_license(interaction.user.id)
        await interaction.response.send_message(
            "📜 انسخ هذا الكود وشغّله. **مربوط بجهازك الأول**، وإذا أعطيته لشخص ما راح يشتغل عنده:\n```lua\n"
            + loader_line(u["key"]) + "\n```",
            ephemeral=True,
        )

    @discord.ui.button(label="Get Role", emoji="👤", style=discord.ButtonStyle.primary, custom_id="kp:role", row=1)
    async def get_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not active_license(interaction.user.id):
            await interaction.response.send_message("🔒 ما عندك ترخيص فعّال.", ephemeral=True)
            return
        await interaction.response.send_message(
            "رتبة Buyer تُضاف يدوياً من إدارة السيرفر / Buyer Role is assigned manually by server staff.",
            ephemeral=True,
        )

    @discord.ui.button(label="Reset HWID", emoji="⚙️", style=discord.ButtonStyle.secondary, custom_id="kp:reset", row=1)
    async def reset(self, interaction: discord.Interaction, button: discord.ui.Button):
        u = active_license(interaction.user.id)
        if not u:
            await interaction.response.send_message("🔒 ما عندك ترخيص فعّال.", ephemeral=True)
            return
        left = u["last_reset"] + RESET_COOLDOWN - time.time()
        if left > 0:
            await interaction.response.send_message(
                "⏳ تقدر تعمل Reset بعد **" + str(int(left // 3600) + 1) + "** ساعة.", ephemeral=True
            )
            return
        u["resets"] += 1
        u["last_reset"] = time.time()
        old_hwid = u.get("hwid")
        u["hwid"] = None
        save()
        await interaction.response.send_message(
            "✅ تم تصفير ربط الجهاز. أول جهاز تشغّل عليه السكربت بعد الآن يتسجّل.", ephemeral=True
        )
        await notify_owners(
            "⚙️ **Reset HWID**\nالمشتري: " + interaction.user.mention + " (`" + str(interaction.user.id) + "`)\n"
            "عدد المرات الكلي: **" + str(u["resets"]) + "**"
        )

    @discord.ui.button(label="Get Stats", emoji="📊", style=discord.ButtonStyle.secondary, custom_id="kp:stats", row=2)
    async def stats(self, interaction: discord.Interaction, button: discord.ui.Button):
        u = DATA["users"].get(str(interaction.user.id))
        if not u:
            await interaction.response.send_message("ما عندك ترخيص مسجّل.", ephemeral=True)
            return
        e = discord.Embed(title="📊 إحصائياتك", color=BLUE)
        e.add_field(name="الحالة", value="فعّال ✅" if active_license(interaction.user.id) else "منتهي ❌", inline=True)
        e.add_field(name="ينتهي", value=fmt_expiry(u), inline=True)
        e.add_field(name="تاريخ التفعيل", value="<t:" + str(int(u["redeemed"])) + ":D>", inline=True)
        e.add_field(name="عدد الـ Reset", value=str(u["resets"]), inline=True)
        await interaction.response.send_message(embed=e, ephemeral=True)


# ============================================================
#                        البوت
# ============================================================
intents = discord.Intents.default()


class KeyBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, status=discord.Status.invisible)

    async def setup_hook(self):
        self.add_view(PanelView())
        await self.tree.sync()


bot = KeyBot()


@bot.event
async def on_ready():
    print("✅ شغّال كـ", bot.user)
    if ALLOWED_GUILDS:
        for g in bot.guilds:
            if g.id not in ALLOWED_GUILDS:
                await g.leave()


@bot.event
async def on_guild_join(guild):
    if ALLOWED_GUILDS and guild.id not in ALLOWED_GUILDS:
        await guild.leave()


@bot.tree.command(name="panel", description="انشر لوحة التحكم (للأونر)")
async def panel(interaction: discord.Interaction):
    if not is_owner(interaction.user):
        await interaction.response.send_message("🔒 للأونر فقط.", ephemeral=True)
        return
    e = discord.Embed(
        title=PROJECT_NAME + " Control Panel",
        description="لوحة التحكم الخاصة بمشروع **" + PROJECT_NAME + "**.\n"
        "إذا كنت مشتري، اضغط الأزرار بالأسفل لتفعيل مفتاحك أو استلام المشروع أو الرتبة.",
        color=BLUE,
    )
    await interaction.response.send_message(embed=e, view=PanelView())


@bot.tree.command(name="genkey", description="توليد مفاتيح جديدة (للأونر)")
@app_commands.describe(count="عدد المفاتيح (1-20)", days="مدة الصلاحية بالأيام (0 = مدى الحياة)")
async def genkey(interaction: discord.Interaction, count: app_commands.Range[int, 1, 20] = 1,
                 days: app_commands.Range[int, 0, 3650] = 30):
    if not is_owner(interaction.user):
        await interaction.response.send_message("🔒 للأونر فقط.", ephemeral=True)
        return
    keys = []
    for _ in range(count):
        k = "-".join(secrets.token_hex(2).upper() for _ in range(3))
        DATA["keys"][k] = {"days": days, "used_by": None}
        keys.append(k)
    save()
    await interaction.response.send_message(
        "🔑 المفاتيح (" + ("مدى الحياة" if not days else str(days) + " يوم") + "):\n```\n" + "\n".join(keys) + "\n```",
        ephemeral=True,
    )


@bot.tree.command(name="revoke", description="سحب ترخيص مشتري (للأونر)")
async def revoke(interaction: discord.Interaction, member: discord.Member):
    if not is_owner(interaction.user):
        await interaction.response.send_message("🔒 للأونر فقط.", ephemeral=True)
        return
    u = DATA["users"].pop(str(member.id), None)
    if not u:
        await interaction.response.send_message("هذا العضو ما عنده ترخيص.", ephemeral=True)
        return
    save()
    await interaction.response.send_message("✅ تم سحب الترخيص من " + member.mention + ". رتبة Buyer تبقى يدوية / Buyer Role remains manual.", ephemeral=True)


if __name__ == "__main__":
    server_port = int(os.environ["SERVER_PORT"])
    print("SERVER_PORT =", server_port)

    Thread(
        target=lambda: _web.run(
            host="0.0.0.0",
            port=server_port
        ),
        daemon=True
    ).start()

    bot.run(TOKEN)