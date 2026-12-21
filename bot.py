import asyncio
import os
import time

import discord
from gql import gql
from mcc_api.island import client, set_api_key

# ============================================================
#  Your token, API key and channel ID live in config.txt
#  (in the same folder as this file). Fill that file in ONCE,
#  and you never need to touch this file for them again.
# ============================================================
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.txt")


def load_config():
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            f.write("DISCORD_TOKEN=\nMCC_API_KEY=\nCHANNEL_ID=\n")
        return {}
    values = {}
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


CONFIG = load_config()
DISCORD_TOKEN = CONFIG.get("DISCORD_TOKEN", "") or os.getenv("DISCORD_TOKEN", "")
MCC_API_KEY = CONFIG.get("MCC_API_KEY", "") or os.getenv("MCC_API_KEY", "")
try:
    CHANNEL_ID = int(CONFIG.get("CHANNEL_ID", "") or os.getenv("CHANNEL_ID", "") or 0)
except ValueError:
    CHANNEL_ID = 0

# ============================================================
#  SETTINGS (you can leave these alone)
# ============================================================
STAT_KEY = "sky_battle_quads_players_killed"
UPDATE_MINUTES = 10

# True  = show each player's server emoji after their name (plain text list, no colors)
# False = colored table (gold top 3), no emojis
USE_PLAYER_EMOJIS = True

# True  = names on the left, kills lined up in a column on the right
# False = one simple line per player ("1. Name - 243 kills")
USE_COLUMNS = False

# Text size: "" = normal, "###" = bigger, "##" = even bigger, "#" = huge.
# (Bigger text is always bold, because that's how Discord makes headings.)
TEXT_SIZE = ""

# Invisible spacing put before rank numbers 1-9 so their names line up with #10.
# If names look too far right, try "\u2009" (thinner). Too far left, try "\u2007" (wider).
RANK_PAD = "\u2002"

# Colors (only used when USE_PLAYER_EMOJIS is False). Discord only has these text colors:
#   30 = dark gray   31 = red     32 = green   33 = gold/yellow
#   34 = blue        35 = pink    36 = cyan    37 = white
# Put "0;" in front for normal text or "1;" for bold, e.g. "1;33" is bold gold.
# Discord has no true silver, so white is the closest.
COLOR_1ST = "1;33"    # gold
COLOR_2ND = "1;33"    # gold
COLOR_3RD = "1;33"    # gold
COLOR_REST = "0;37"   # 4th to 10th (white)

MESSAGE_FILE = os.path.join(HERE, "message_id.txt")

QUERY = gql("""
query {
  statistic(key: "%s") {
    leaderboard(amount: 10, rotation: DAILY) {
      rank
      value
      player {
        username
      }
    }
  }
}
""" % STAT_KEY)


def fetch_top10():
    """Ask the API for the top 10. Waits and retries if it says 'slow down'."""
    for attempt in range(5):
        try:
            data = client.execute(QUERY)
            return data["statistic"]["leaderboard"] or []
        except Exception as error:
            if "429" in str(error):
                print("API said slow down. Waiting 30 seconds...")
                time.sleep(30)
            else:
                raise
    raise RuntimeError("Still rate limited after 5 tries")


TITLE_TEXT = "Sky Battle - Top 10 Daily Kills"
TITLE_ICON_NAME = "skybattle"        # the server emoji shown before and after the title (if it is missing, the title has no icon)


def make_title(emoji_map):
    icon = emoji_map.get(TITLE_ICON_NAME, "")
    if icon:
        return "%s %s %s" % (icon, TITLE_TEXT, icon)
    return TITLE_TEXT


def build_embed(rows, emoji_map):
    footer = "Updated <t:%d:R>." % int(time.time())

    if USE_PLAYER_EMOJIS:
        name_lines = []
        kill_lines = []
        simple_lines = []
        size = (TEXT_SIZE + " ") if TEXT_SIZE else ""
        for row in rows:
            player = row.get("player")
            name = player["username"] if player else "(hidden player)"
            emoji = emoji_map.get(name.lower(), "") if player else ""
            shown = discord.utils.escape_markdown(name)


            # The zero-width character in front stops Discord from trimming the pad on line 1
            pad = ("\u200b" + RANK_PAD) if row["rank"] < 10 else ""
            left = "%s**%d.** %s" % (pad, row["rank"], shown)
            if emoji:
                left += " " + emoji
            name_lines.append(size + left)
            if row["rank"] <= 3:
                kill_text = "**\\- %d**" % row["value"]
            else:
                kill_text = "\u200b\\- %d" % row["value"]   # hidden char stops Discord making a bullet
            kill_lines.append(size + kill_text)
            simple_lines.append(size + "%s - %d kills" % (left, row["value"]))

        if USE_COLUMNS and name_lines:
            embed = discord.Embed(title=make_title(emoji_map), color=0x00E5FF)
            embed.add_field(name="\u200b", value="\n".join(name_lines), inline=True)
            embed.add_field(name="\u200b", value="\n".join(kill_lines), inline=True)
            embed.add_field(name="\u200b", value=footer, inline=False)
            return embed

        if not simple_lines:
            simple_lines.append("No kills yet today.")
        description = "\n".join(simple_lines) + "\n\n" + footer
    else:
        ESC = "\u001b"
        RESET = ESC + "[0m"
        colors = {
            1: ESC + "[" + COLOR_1ST + "m",
            2: ESC + "[" + COLOR_2ND + "m",
            3: ESC + "[" + COLOR_3RD + "m",
        }
        default_color = ESC + "[" + COLOR_REST + "m"

        lines = []
        for row in rows:
            player = row.get("player")
            name = player["username"] if player else "(hidden player)"
            text = "%2d  %-16s  %5d" % (row["rank"], name, row["value"])
            lines.append(colors.get(row["rank"], default_color) + text + RESET)
        if not lines:
            lines.append("No kills yet today.")
        description = "```ansi\n" + "\n".join(lines) + "\n```\n" + footer

    return discord.Embed(
        title=make_title(emoji_map),
        description=description,
        color=0x00E5FF,
    )


def load_message_id():
    try:
        with open(MESSAGE_FILE, "r") as f:
            return int(f.read().strip())
    except Exception:
        return None


def save_message_id(message_id):
    with open(MESSAGE_FILE, "w") as f:
        f.write(str(message_id))


class StatsBot(discord.Client):
    async def setup_hook(self):
        if os.getenv("RUN_ONCE") != "1":
            self.bg_task = asyncio.create_task(self.update_forever())

    async def on_ready(self):
        print("Logged in as", self.user)
        if os.getenv("RUN_ONCE") == "1":
            try:
                await self.do_one_update()
            except Exception as error:
                self.run_failed = True
                print("Scheduled update failed:", repr(error))
            finally:
                await self.close()

    async def update_forever(self):
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await self.do_one_update()
            except Exception as error:
                print("Update failed (will try again next time):", repr(error))
            await asyncio.sleep(UPDATE_MINUTES * 60)

    async def do_one_update(self):
        rows = await asyncio.to_thread(fetch_top10)
        channel = self.get_channel(CHANNEL_ID) or await self.fetch_channel(CHANNEL_ID)

        # Look up the server's emojis by name (an emoji named Lessiplay matches player Lessiplay)
        emoji_map = {}
        guild = getattr(channel, "guild", None)
        if guild is not None:
            for emoji in guild.emojis:
                if emoji.available:
                    emoji_map[emoji.name.lower()] = str(emoji)

        embed = build_embed(rows, emoji_map)

        message_id = load_message_id()
        if message_id:
            try:
                message = await channel.fetch_message(message_id)
                await message.edit(embeds=[embed])
                print("Updated at", time.strftime("%H:%M:%S"))
                return
            except discord.NotFound:
                pass

        # GitHub Actions uses a fresh temporary computer for each run, so
        # message_id.txt is not kept between runs. Find our previous post
        # by checking recent messages sent by this bot.
        if self.user is not None and hasattr(channel, "history"):
            async for previous in channel.history(limit=100):
                if (
                    previous.author.id == self.user.id
                    and any(e.title and "Top 10 Daily Kills" in e.title   # matches the old and the new title
                            for e in previous.embeds)
                ):
                    await previous.edit(embeds=[embed])
                    print("Updated existing leaderboard at", time.strftime("%H:%M:%S"))
                    return

        message = await channel.send(embed=embed)
        save_message_id(message.id)
        print("Posted new message at", time.strftime("%H:%M:%S"))


def main():
    if not DISCORD_TOKEN or not MCC_API_KEY or CHANNEL_ID == 0:
        print("Open config.txt (in the same folder) in Notepad and fill in all three lines first.")
        return
    set_api_key(MCC_API_KEY)
    bot = StatsBot(intents=discord.Intents.default())
    bot.run(DISCORD_TOKEN)
    if getattr(bot, "run_failed", False):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
