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
STAT_KEY = "sky_battle_quads_players_killed"          # kills
WINS_KEY = "sky_battle_quads_survival_first_place"    # 1st place finishes (wins)
UPDATE_MINUTES = 10

# Text size: "" = normal, "###" = bigger, "##" = even bigger, "#" = huge.
# (Bigger text is always bold, because that's how Discord makes headings.)
TEXT_SIZE = ""

# Invisible spacing put before rank numbers 1-9 so their names line up with #10.
# If names look too far right, try "\u2009" (thinner). Too far left, try "\u2007" (wider).
RANK_PAD = "\u2002"

MESSAGE_FILE = os.path.join(HERE, "message_id.txt")

def make_query(key):
    return gql("""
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
""" % key)


def fetch_top10(key=STAT_KEY):
    """Ask the API for the top 10 of a stat. Waits and retries if it says 'slow down'."""
    query = make_query(key)
    for attempt in range(5):
        try:
            data = client.execute(query)
            return data["statistic"]["leaderboard"] or []
        except Exception as error:
            if "429" in str(error):
                print("API said slow down. Waiting 30 seconds...")
                time.sleep(30)
            else:
                raise
    raise RuntimeError("Still rate limited after 5 tries")


# One message holds both lists. It has no title of its own: it starts with two headings.
HEADING_MARK = "### "                                   # the heading style (bold and a little bigger)
KILLS_HEADING = "Sky Battle - Top 10 Daily Kills"
WINS_HEADING = "Sky Battle - Top 10 Daily Wins"
TITLE_ICON_NAME = "skybattle"                           # the server emoji shown before and after each heading (if it is missing, no icon)
COLOR = 0xFF8C00


def heading_line(text, emoji_map=None):
    icon = (emoji_map or {}).get(TITLE_ICON_NAME, "")
    if icon:
        return "%s%s %s %s" % (HEADING_MARK, icon, text, icon)
    return HEADING_MARK + text


def is_our_message(embed):
    """True for the message this bot keeps editing: the new one (starts with the kills heading) or the old one (had the kills title)."""
    if embed.title and "Top 10 Daily Kills" in embed.title:
        return True
    first_line = (embed.description or "").split("\n", 1)[0]
    return first_line.startswith(HEADING_MARK) and "Top 10 Daily Kills" in first_line


def section_lines(rows, emoji_map, word, nothing_text):
    size = (TEXT_SIZE + " ") if TEXT_SIZE else ""
    lines = []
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
        lines.append(size + "%s - %d %s" % (left, row["value"], word))
    if not lines:
        lines.append(nothing_text)
    return "\n".join(lines)


def old_wins_text(old_description):
    """Takes the wins list out of an earlier message (used when the wins lookup failed, so the old list stays). None if not found."""
    if not old_description:
        return None
    lines = old_description.split("\n")
    for number, line in enumerate(lines):
        if line.startswith(HEADING_MARK) and WINS_HEADING in line:
            rest = "\n".join(lines[number + 1:])
            cut = rest.find("\n\nUpdated <t:")
            if cut >= 0:
                rest = rest[:cut]
            return rest.strip("\n") or None
    return None


def build_embed(kills_rows, wins_rows, emoji_map, old_text=None):
    """kills_rows / wins_rows = the top 10 lists. If wins_rows is None (the lookup failed), the wins list from the old message stays."""
    kills = section_lines(kills_rows, emoji_map, "kills", "No kills yet today.")
    if wins_rows is not None:
        wins = section_lines(wins_rows, emoji_map, "wins", "No wins yet today.")
    else:
        wins = old_wins_text(old_text) or "Wins are not available right now."
    description = "%s\n%s\n%s\n%s\n\nUpdated <t:%d:R>." % (
        heading_line(KILLS_HEADING, emoji_map), kills,
        heading_line(WINS_HEADING, emoji_map), wins,
        int(time.time()))
    return discord.Embed(description=description, color=COLOR)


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
        rows = await asyncio.to_thread(fetch_top10, STAT_KEY)
        wins_rows = None
        try:
            wins_rows = await asyncio.to_thread(fetch_top10, WINS_KEY)
        except Exception as error:
            print("Could not get the wins list (the old one stays):", repr(error))
        channel = self.get_channel(CHANNEL_ID) or await self.fetch_channel(CHANNEL_ID)

        # Look up the server's emojis by name (an emoji named Lessiplay matches player Lessiplay)
        emoji_map = {}
        guild = getattr(channel, "guild", None)
        if guild is not None:
            for emoji in guild.emojis:
                if emoji.available:
                    emoji_map[emoji.name.lower()] = str(emoji)

        # Find the message we posted before, so we edit it instead of posting a new one.
        target = None
        message_id = load_message_id()
        if message_id:
            try:
                target = await channel.fetch_message(message_id)
            except discord.NotFound:
                target = None
        # GitHub Actions uses a fresh temporary computer for each run, so
        # message_id.txt is not kept between runs. Find our previous post
        # by checking recent messages sent by this bot.
        if target is None and self.user is not None and hasattr(channel, "history"):
            async for previous in channel.history(limit=100):
                if previous.author.id == self.user.id and any(is_our_message(e) for e in previous.embeds):
                    target = previous
                    break

        old_text = None
        if target is not None:
            for e in target.embeds:
                if is_our_message(e):
                    old_text = e.description
        embed = build_embed(rows, wins_rows, emoji_map, old_text)

        if target is not None:
            await target.edit(embeds=[embed])
            print("Updated at", time.strftime("%H:%M:%S"))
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
