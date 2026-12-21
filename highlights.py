"""Sky Battle Quads - Daily Highlights.
Runs once a day at 4:55am New York time.
 1. It takes the players who were active during the day that just ended (the active players bot saves that list).
 2. It reads their lifetime stats.
 3. It subtracts the numbers saved last time (the base list) to get that day's stats, and posts the best of each.
 4. It saves the new numbers into the base list, ready for tomorrow."""
import json
import os
import time
from datetime import datetime, timedelta

import discord

import active
from mcc_api.island import set_api_key

TITLE = "Sky Battle Quads - Daily Highlights"
CHANNEL_SETTING = "NEWS_CHANNEL_ID"     # the GitHub secret that holds the highlights channel's ID
BASE_FILE = os.path.join(active.HERE, "highlights_base.json")
BLOCKS_KEY = "sky_battle_quads_blocks_placed"     # lifetime blocks placed
KEYS = ("k", "g", "w", "sl", "tc", "fw", "as", "b")   # kills, games, wins, Sky Lords, aces, Fallen Warriors, assists, blocks
MIN_GAMES = 10                          # ratio stats (KPG, KDR, WLR, APG, BPG) need at least this many games that day
BATCH_SIZE = 12                         # players per request (8 stats each)
PAUSE_SECONDS = 3                       # wait after every request, so this stays gentle on the API
MAX_TIED = 5                            # when more players than this are tied, the rest are shown as "and N more"
BUDGET_MINUTES = 20                     # stop looking players up after this long
RUN_DELAY_MINUTES = 45                  # a run that starts up to 45 minutes after 5:00am still counts the day that just ended
EMPTY = "-"
# Emoji shown after the brackets when the top number reaches a tier: (number needed, server emoji name).
# The highest tier reached is shown; if its emoji is missing from the server, the next one down is used.
LINE_EMOJIS = {
    "Most Wins": [(5, "5wins")],
    "Most Assists": [(10, "10assists")],
    "Most Sky Lords": [(1, "skylord"), (2, "2_skylords"), (3, "3_skylords")],
    "Most Fallen Warriors": [(1, "fallenwarrior"), (2, "2_fallenwarriors"), (3, "3_fallenwarriors")],
    "Most Aces": [(1, "ace"), (2, "2_aces"), (3, "3_aces")],
}
# One-time allowance: the one-time scan was run on this day, and nobody had played yet when it ran,
# so the very first run is allowed to post that day's stats. It can only be used once.
FIRST_POST_DAY = "2026-12-20"


def stats_query(batch):
    parts = []
    for i, uuid in enumerate(batch):
        parts.append(
            'p%d: player(uuid: "%s") { username statistics { '
            'k: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'g: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'w: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'sl: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'tc: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'fw: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'as: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'b: rotationValue(rotation: LIFETIME, statisticKey: "%s") } }'
            % (i, uuid, active.STAT_KEY, active.GAMES_KEY, active.WINS_KEY, active.SKY_LORD_KEY,
               active.TEAM_CRUSHER_KEY, active.FALLEN_KEY, active.ASSISTS_KEY, BLOCKS_KEY)
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def read_numbers(uuids, deadline, on_group=None):
    """Looks players up one request at a time. Returns {uuid: {"name": ..., "nums": {k: ..., g: ...}}}.
    Players with hidden stats can't be read and are left out. on_group(found so far) is called after each request."""
    found = {}
    for start in range(0, len(uuids), BATCH_SIZE):
        if time.time() > deadline:
            print("Out of time, carrying on with the players I have.")
            break
        batch = uuids[start:start + BATCH_SIZE]
        try:
            data = active.run_query(stats_query(batch))
        except Exception as error:
            print("One group of lookups failed, skipping it:", str(error)[:150])
            time.sleep(PAUSE_SECONDS)
            continue
        for i, uuid in enumerate(batch):
            player = data.get("p%d" % i)
            stats = (player or {}).get("statistics")
            if not stats or stats.get("g") is None:      # hidden stats, or never played Quads
                continue
            # a stat the player never earned comes back empty: that means 0
            found[uuid] = {"name": player.get("username"), "nums": {k: (stats.get(k) or 0) for k in KEYS}}
        if on_group:
            on_group(found)
        time.sleep(PAUSE_SECONDS)
    return found


def load_base():
    """highlights_base.json: {"updated": "2026-12-20", "players": {uuid: {k, g, w, sl, tc, fw, as, b}}}
    "updated" is the day (named after the date it started) the base list was last brought up to date."""
    base = {}
    if os.path.exists(BASE_FILE):
        try:
            with open(BASE_FILE, "r", encoding="utf-8") as f:
                base = json.load(f)
        except Exception:
            base = {}
    if not isinstance(base.get("players"), dict):
        base["players"] = {}
    base.setdefault("updated", "")
    return base


def save_base(base):
    with open(BASE_FILE, "w", encoding="utf-8") as f:
        json.dump(base, f, separators=(",", ":"))


def day_totals(before, after):
    """How much each stat went up, or None if anything is missing or went backwards."""
    totals = {}
    for key in KEYS:
        if before.get(key) is None or after.get(key) is None or after[key] < before[key]:
            return None
        totals[key] = after[key] - before[key]
    return totals


def pick_best(rows, value_of):
    """rows = [(name, totals)]. Returns (best value, [names of everyone who has it]) or None."""
    best = None
    names = []
    for name, totals in rows:
        value = value_of(totals)
        if value is None or value <= 0:
            continue
        if best is None or value > best:
            best, names = value, [name]
        elif value == best:
            names.append(name)
    if best is None:
        return None
    return best, names


def whole(value):
    return "{:,}".format(int(value))


def ratio(value):
    return "%.2f" % value


def with_emoji(name, emoji_map):
    """A name followed by the server emoji named after the player (if there is one), like the Top 10 bot does."""
    text = discord.utils.escape_markdown(name)
    emoji = emoji_map.get(name.lower())
    return text + " " + emoji if emoji else text


def show_names(names, emoji_map):
    names = sorted(names, key=str.lower)
    shown = [with_emoji(n, emoji_map) for n in names[:MAX_TIED]]
    text = ", ".join(shown)
    if len(names) > MAX_TIED:
        text += " and %d more" % (len(names) - MAX_TIED)
    return text


def make_line(label, best, number_format, emoji_map):
    if not best:
        return "%s - %s" % (label, EMPTY)
    value, names = best
    text = "%s - %s (%s)" % (label, show_names(names, emoji_map), number_format(value))
    for needed, emoji_name in reversed(LINE_EMOJIS.get(label, [])):       # highest tier first
        if value >= needed and emoji_map.get(emoji_name):
            text += " " + emoji_map[emoji_name]
            break
    return text


def build_text(rows, label_date, emoji_map=None):
    emoji_map = emoji_map or {}

    def line(label, best, number_format):
        return make_line(label, best, number_format, emoji_map)

    def games_ok(t):
        return t["g"] >= MIN_GAMES

    def kills(t): return t["k"]
    def wins(t): return t["w"]
    def assists(t): return t["as"]
    def deaths(t): return t["g"] - t["w"] if t["g"] >= t["w"] else None
    def games(t): return t["g"]
    def kpg(t): return t["k"] / t["g"] if games_ok(t) else None
    def kdr(t):
        d = deaths(t)
        return t["k"] / d if games_ok(t) and d else None
    def wlr(t):
        d = deaths(t)
        return t["w"] / d if games_ok(t) and d else None      # a day with no losses at all can't be divided
    def apg(t): return t["as"] / t["g"] if games_ok(t) else None
    def bpg(t): return t["b"] / t["g"] if games_ok(t) else None
    def lords(t): return t["sl"]
    def fallen(t): return t["fw"]
    def aces(t): return t["tc"]

    best = lambda fn: pick_best(rows, fn)
    group1 = [
        line("Most Kills", best(kills), whole),
        line("Most Wins", best(wins), whole),
        line("Most Assists", best(assists), whole),
        line("Most Deaths", best(deaths), whole),
        line("Most Games Played", best(games), whole),
    ]
    group2 = [
        line("Highest KPG", best(kpg), ratio),
        line("Highest WLR", best(wlr), ratio),
        line("Highest KDR", best(kdr), ratio),
        line("Highest APG", best(apg), ratio),
        line("Highest BPG", best(bpg), ratio),
    ]
    group3 = [
        line("Most Sky Lords", best(lords), whole),
        line("Most Fallen Warriors", best(fallen), whole),
        line("Most Aces", best(aces), whole),
    ]
    date_text = "%s %d, %d" % (label_date.strftime("%b"), label_date.day, label_date.year)
    footer = "These are the stats for %s" % date_text
    return "\n".join(group1) + "\n\n" + "\n".join(group2) + "\n\n" + "\n".join(group3) + "\n\n" + footer


def send_new_message(token, channel_id, make_embed):
    """Posts a NEW message in the channel (the old days stay there as a record). Returns True if it was sent."""
    outcome = {"ok": False}
    bot = discord.Client(intents=discord.Intents.default())

    @bot.event
    async def on_ready():
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            # Look up the server's emojis by name (an emoji named after a player matches that player)
            emoji_map = {}
            guild = getattr(channel, "guild", None)
            if guild is not None:
                for emoji in guild.emojis:
                    if emoji.available:
                        emoji_map[emoji.name.lower()] = str(emoji)
            await channel.send(embed=make_embed(emoji_map))
            print("Posted a new message:", TITLE)
            outcome["ok"] = True
        except Exception as error:
            print("Could not post to Discord:", repr(error))
        finally:
            await bot.close()

    bot.run(token)
    return outcome["ok"]


def main():
    token = active.setting("DISCORD_TOKEN")
    api_key = active.setting("MCC_API_KEY")
    channel_id = active.to_int(active.setting(CHANNEL_SETTING))
    if not token or not api_key or not channel_id:
        print("Missing DISCORD_TOKEN, MCC_API_KEY or %s." % CHANNEL_SETTING)
        raise SystemExit(1)
    set_api_key(api_key)

    started = time.time()
    deadline = started + BUDGET_MINUTES * 60

    # Which day are we posting about? The day that has just ended (or is about to end).
    label = active.day_label(datetime.now(active.NY) - timedelta(minutes=RUN_DELAY_MINUTES))
    print("Stats for the day that started on", label)

    entry = active.load_active_days()["days"].get(str(label))
    if not entry:
        print("The active players bot has no list for that day, so there is nothing to do.")
        raise SystemExit(1)
    played = list(entry.get("played", []))
    flagged = set(entry.get("flagged", []))
    to_read = list(dict.fromkeys(played + sorted(flagged)))
    print("Players who played: %d | back from hidden stats (not counted today): %d" % (len(played), len(flagged)))

    base = load_base()
    # A post only makes sense if the base list was brought up to date at the end of the day before.
    # (The first run after the one-time scan only saves numbers, and so does the first run after a missed day.)
    can_post = base["updated"] == str(label - timedelta(days=1))
    first_post = False
    if (not can_post and str(label) == FIRST_POST_DAY and base["updated"] == FIRST_POST_DAY
            and not base.get("first_post_used")):
        can_post = True
        first_post = True
        print("Using the one-time allowance to post the first day.")
    print("Base list last updated for:", base["updated"] or "never", "| will post:", "yes" if can_post else "no, saving numbers only")

    found = read_numbers(to_read, deadline)
    print("Players I could read now: %d of %d" % (len(found), len(to_read)))

    names = active.load_players()
    played_set = set(played)
    rows = []
    for uuid, info in found.items():
        before = base["players"].get(uuid)
        if can_post and before and uuid in played_set and uuid not in flagged:
            totals = day_totals(before, info["nums"])
            if totals and totals["g"] > 0:
                rows.append((info.get("name") or names.get(uuid) or uuid, totals))
    print("Players counted: %d" % len(rows))

    def save_new_numbers():
        for uuid, info in found.items():
            base["players"][uuid] = info["nums"]
        base["updated"] = str(label)
        if first_post:
            base["first_post_used"] = True
        save_base(base)

    if not can_post:
        save_new_numbers()
        print("Saved the numbers. No post this time. Done in %d seconds." % (time.time() - started))
        return

    def make_embed(emoji_map):
        text = build_text(rows, label, emoji_map)
        print(text)
        return discord.Embed(title=TITLE, description=text, color=0x00E5FF)

    if not send_new_message(token, channel_id, make_embed):
        raise SystemExit(1)                               # nothing was saved, so running it again is safe
    save_new_numbers()
    print("Done in %d seconds." % (time.time() - started))


if __name__ == "__main__":
    main()
