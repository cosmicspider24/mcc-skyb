"""Sky Battle - Daily Highlights.
Runs once a day at 4:55am New York time.
 1. It takes the players who were active during the day that just ended (the active players bot saves that list).
 2. It reads their lifetime stats.
 3. It subtracts the numbers saved last time (the base list) to get that day's stats, and posts the best of each.
 4. It saves the new numbers into the base list, ready for tomorrow.
 5. If somebody has been #1 in a stat for several days in a row, sentences about it go under the date line."""
import asyncio
import json
import os
import time
from datetime import datetime, timedelta

import discord

import active
from mcc_api.island import set_api_key

TITLE = "Sky Battle - Daily Highlights"
CHANNEL_SETTING = "NEWS_CHANNEL_ID"     # the GitHub secret that holds the highlights channel's ID
BASE_FILE = os.path.join(active.HERE, "highlights_base.json")
BLOCKS_KEY = "sky_battle_quads_blocks_placed"     # lifetime blocks placed
KEYS = ("k", "g", "w", "sl", "tc", "fw", "as", "b")   # kills, games, wins, Sky Lords, aces, Fallen Warriors, assists, blocks
MIN_GAMES = 10                          # ratio stats (KPG, KDR, WLR, APG, BPG) need at least this many games that day
BATCH_SIZE = 12                         # players per request (8 stats each)
PAUSE_SECONDS = 3                       # wait after every request, so this stays gentle on the API
BUDGET_MINUTES = 20                     # stop looking players up after this long
RUN_DELAY_MINUTES = 45                  # a run that starts up to 45 minutes after 5:00am still counts the day that just ended
EMPTY = "N/A"
MESSAGE_LIMIT = 2000                    # the most characters Discord allows in a plain message
MAX_REACTIONS = 20                      # Discord allows at most 20 different reactions on one message
REACTION_PAUSE = 0.5                    # seconds between reactions, to stay gentle with Discord
# The small server emoji shown at the start of each line (matched by name, capitals don't matter).
# A line whose emoji is missing from the server is shown without one.
ICONS = {
    "Most Kills": "elim",
    "Most Wins": "wins",
    "Most Assists": "assist",
    "Most Games": "star_level",
    "Highest KPG": "cl100",
    "Highest WLR": "cl90",
    "Highest KDR": "cl80",
    "Highest APG": "cl70",
    "Highest BPG": "cl60",
    "Most Sky Lords": "sl",
    "Most Fallen Warriors": "fw",
    "Most Team Crushers": "tc",
}
FOOTER_ICON = "calendar"                # the icon in front of the date line
TITLE_ICON = "skybattle"                # the icon for the title
USE_TITLE_ICON = True                   # the icon goes on both sides of the title
# One-time allowance: the one-time scan was run on this day, and nobody had played yet when it ran,
# so the very first run is allowed to post that day's stats. It can only be used once.
FIRST_POST_DAY = "2026-12-20"

# ---- Streaks: being #1 in the same stat day after day ----
STREAK_MIN = 3                          # a streak is mentioned once it is this many days long
STREAK_ICON = "streak"                  # the server emoji at the start of each streak sentence
PROPER_NAMES = ("Sky Lords", "Fallen Warriors", "Team Crushers")   # kept with capitals inside the streak sentences
ACRONYMS = ("KPG", "WLR", "KDR", "APG", "BPG")   # kept in capitals inside the streak sentences
# The winners of the first two days, copied from the posts (the starting history for the streaks).
# It is only used once, the first time the streaks are worked out. Names are matched to players by username.
SEED_DAYS = [
    ("2026-12-21", {
        "Most Kills": ["Oliver_Piper"], "Most Wins": ["Oliver_Piper"], "Most Assists": ["Oliver_Piper"],
        "Most Games": ["Oliver_Piper"],
        "Highest KPG": ["SoulXSpider"], "Highest WLR": ["GoatedPig2013"], "Highest KDR": ["GoatedPig2013"],
        "Highest APG": ["TurtleOnMC"], "Highest BPG": ["Meowicly"],
        "Most Sky Lords": ["Oliver_Piper"], "Most Fallen Warriors": ["Oliver_Piper"], "Most Team Crushers": ["Oliver_Piper"],
    }),
    ("2026-12-22", {
        "Most Kills": ["Oliver_Piper"], "Most Wins": ["Oliver_Piper"], "Most Assists": ["Dohntay"],
        "Most Games": ["Oliver_Piper"],
        "Highest KPG": ["Oliver_Piper"], "Highest WLR": ["Bafes"], "Highest KDR": ["JudicatorJuan"],
        "Highest APG": ["Croticm"], "Highest BPG": ["Meowicly"],
        "Most Sky Lords": ["Oliver_Piper"], "Most Fallen Warriors": ["Oliver_Piper"], "Most Team Crushers": ["Oliver_Piper"],
    }),
]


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
    return str(int(value))


def ratio(value):
    return "%.2f" % value


def show_names(names, counts=None):
    """Every name that has the top number. The player who is #1 in more stats goes first;
    if that is equal, alphabetical order."""
    counts = counts or {}
    ordered = sorted(names, key=lambda n: (-counts.get(n, 0), n.lower()))
    return ", ".join(discord.utils.escape_markdown(n) for n in ordered)


def make_line(label, best, number_format, emoji_map, counts=None):
    icon = emoji_map.get(ICONS.get(label, ""), "")
    start = icon + " " if icon else ""
    if not best:
        return "%s**%s** - %s" % (start, label, EMPTY)
    value, names = best
    return "%s**%s** - %s (**%s**)" % (start, label, show_names(names, counts), number_format(value))


def build_text(rows, label_date, emoji_map=None, record=None):
    """record, if given, is filled with {stat label: (best value, [names]) or None}: who was #1 in each stat."""
    emoji_map = emoji_map or {}

    counts = {}     # how many stats each player is #1 in (ties count), for ordering tied names

    def line(label, best, number_format):
        if record is not None:
            record[label] = best
        return make_line(label, best, number_format, emoji_map, counts)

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
    specs1 = [("Most Kills", kills, whole), ("Most Wins", wins, whole),
              ("Most Assists", assists, whole), ("Most Games", games, whole)]
    specs2 = [("Highest KPG", kpg, ratio), ("Highest WLR", wlr, ratio), ("Highest KDR", kdr, ratio),
              ("Highest APG", apg, ratio), ("Highest BPG", bpg, ratio)]
    specs3 = [("Most Sky Lords", lords, whole), ("Most Fallen Warriors", fallen, whole),
              ("Most Team Crushers", aces, whole)]
    for _label, fn, _format in specs1 + specs2 + specs3:     # first count who is #1 in how many stats
        result = best(fn)
        if result:
            for name in result[1]:
                counts[name] = counts.get(name, 0) + 1
    group1 = [line(label, best(fn), number_format) for label, fn, number_format in specs1]
    group2 = [line(label, best(fn), number_format) for label, fn, number_format in specs2]
    group3 = [line(label, best(fn), number_format) for label, fn, number_format in specs3]
    date_text = "%s %d, %d" % (label_date.strftime("%b"), label_date.day, label_date.year)
    footer_icon = emoji_map.get(FOOTER_ICON, "")
    footer = (footer_icon + " " if footer_icon else "") + "Stats for %s." % date_text
    return "\n".join(group1) + "\n\n" + "\n".join(group2) + "\n\n" + "\n".join(group3) + "\n\n" + footer


def update_streaks(old, label, winners):
    """old = the saved record {"day": "2026-12-22", "stats": {stat label: {uuid: days in a row}}} (or None).
    winners = {stat label: [uuids that were #1 that day]}. Returns the new record for day `label`.
    Somebody keeps their streak only if they were #1 in the same stat the day before. If the saved record is
    not from the day before (a missed day), nobody has a streak to continue."""
    previous = {}
    if old and old.get("day") == str(label - timedelta(days=1)) and isinstance(old.get("stats"), dict):
        previous = old["stats"]
    stats = {}
    for stat, uuids in winners.items():
        before = previous.get(stat, {})
        stats[stat] = {uuid: before.get(uuid, 0) + 1 for uuid in uuids}
    return {"day": str(label), "stats": stats}


def seed_streaks(players):
    """Works out the streaks from SEED_DAYS. players = {uuid: username}. Returns the record, and the names it could not match."""
    by_name = {name.lower(): uuid for uuid, name in players.items() if name}
    record = None
    missing = []
    for day_text, wins in SEED_DAYS:
        winners = {}
        for stat, names in wins.items():
            winners[stat] = []
            for name in names:
                uuid = by_name.get(name.lower())
                if uuid:
                    winners[stat].append(uuid)
                elif name not in missing:
                    missing.append(name)
        record = update_streaks(record, datetime.strptime(day_text, "%Y-%m-%d").date(), winners)
    return record, missing


def stat_words(label):
    """'Most Kills' -> 'most kills', 'Highest BPG' -> 'highest BPG' (to fit inside a sentence)."""
    text = label.lower()
    for acronym in ACRONYMS:
        text = text.replace(acronym.lower(), acronym)
    for name in PROPER_NAMES:                                 # Sky Lords, Fallen Warriors and Team Crushers keep their capitals
        text = text.replace(name.lower(), name)
    return text


def join_and(items):
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return "%s and %s" % (items[0], items[1])
    return ", ".join(items[:-1]) + " and " + items[-1]


def a_or_an(days):
    text = str(days)
    return "an" if text.startswith("8") or days in (11, 18) else "a"


def streak_lines(record, display_names, emoji_map, minimum=STREAK_MIN):
    """One sentence per player who is on a streak of at least `minimum` days. display_names = {uuid: name}."""
    labels = [label for label in ICONS]                       # the order the stats appear in the post
    per_player = {}
    for stat, holders in record.get("stats", {}).items():
        for uuid, days in holders.items():
            if days >= minimum and uuid in display_names:
                per_player.setdefault(uuid, {}).setdefault(days, []).append(stat)
    icon = emoji_map.get(STREAK_ICON, "")
    start = icon + " " if icon else ""
    lines = []
    for uuid, by_days in per_player.items():
        segments = []
        for days in sorted(by_days, reverse=True):
            stats = sorted(by_days[days], key=lambda s: labels.index(s) if s in labels else 99)
            segments.append("%s %d-day streak for %s" % (a_or_an(days), days, join_and([stat_words(s) for s in stats])))
        if len(segments) > 1:
            text = ", ".join(segments[:-1]) + ", and " + segments[-1]
        else:
            text = segments[0]
        lines.append((len(text) + len(display_names[uuid]), display_names[uuid].lower(),
                      "%s%s is on %s!" % (start, discord.utils.escape_markdown(display_names[uuid]), text)))
    lines.sort()                                              # the shorter sentences first (same length: alphabetical)
    return [line for _length, _name, line in lines]


async def add_reactions(message, names, emoji_map):
    """Reacts to the message with each player's own server emoji (the emoji named after the player).
    Players without an emoji are skipped. A problem here never affects the post."""
    added = 0
    for name in names:
        if added >= MAX_REACTIONS:
            break
        emoji = emoji_map.get(name.lower())
        if not emoji:
            continue
        try:
            await message.add_reaction(emoji)
            added += 1
            await asyncio.sleep(REACTION_PAUSE)
        except discord.Forbidden:
            print("Could not react: the bot needs the Add Reactions permission in this channel. No more reactions.")
            return
        except Exception as error:
            print("Could not add the reaction for %s: %s" % (name, repr(error)[:100]))
    print("Added %d reactions." % added)


def send_new_message(token, channel_id, make_text, reaction_names=None):
    """Posts a NEW plain message in the channel (the old days stay there as a record). Returns True if it was sent.
    reaction_names, if given, is a function that returns the players to react for (in order)."""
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
            body = make_text(emoji_map)
            title_icon = emoji_map.get(TITLE_ICON, "") if USE_TITLE_ICON else ""
            title_line = "## " + ((title_icon + " ") if title_icon else "") + TITLE + ((" " + title_icon) if title_icon else "")
            content = "%s\n%s" % (title_line, body)
            if len(content) <= MESSAGE_LIMIT:
                message = await channel.send(content=content)
            else:
                # (only if lots of ties with long emoji names make it too long for a plain message)
                message = await channel.send(embed=discord.Embed(title=TITLE, description=body, color=0x00E5FF))
            print("Posted a new message:", TITLE)
            outcome["ok"] = True
            if reaction_names is not None:
                try:
                    await add_reactions(message, reaction_names(), emoji_map)
                except Exception as error:
                    print("Reactions skipped:", repr(error)[:100])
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
    uuid_of = {}                                           # shown name -> uuid (to follow the winners from day to day)
    for uuid, info in found.items():
        before = base["players"].get(uuid)
        if can_post and before and uuid in played_set and uuid not in flagged:
            totals = day_totals(before, info["nums"])
            if totals and totals["g"] > 0:
                shown = info.get("name") or names.get(uuid) or uuid
                rows.append((shown, totals))
                uuid_of[shown] = uuid
    print("Players counted: %d" % len(rows))

    def save_new_numbers(streaks=None):
        for uuid, info in found.items():
            base["players"][uuid] = info["nums"]
        base["updated"] = str(label)
        if first_post:
            base["first_post_used"] = True
        if streaks is not None:
            base["streaks"] = streaks
        save_base(base)

    if not can_post:
        save_new_numbers()
        print("Saved the numbers. No post this time. Done in %d seconds." % (time.time() - started))
        return

    # The streaks start from the winners of the first two days (SEED_DAYS) the first time
    old_streaks = base.get("streaks")
    if old_streaks is None:
        old_streaks, missing = seed_streaks(names)
        print("Starting streak history made from the first days.")
        if missing:
            print("Could not match these names to players (their streak starts fresh):", ", ".join(missing))

    record = {}
    display_names = {uuid: shown for shown, uuid in uuid_of.items()}
    result = {}

    def make_text(emoji_map):
        text = build_text(rows, label, emoji_map, record)
        # who was #1 today -> the new streak counts -> the streak sentences (under the date line)
        winners = {stat: [uuid_of[n] for n in best[1] if n in uuid_of] if best else [] for stat, best in record.items()}
        result["streaks"] = update_streaks(old_streaks, label, winners)
        lines = streak_lines(result["streaks"], display_names, emoji_map)
        if lines:
            text += "\n\n" + "\n".join(lines)
        print(text)
        return text

    def reaction_names():
        """The players who are #1 in something, the one with the most #1s first (same order as the ties)."""
        counts = {}
        for best in record.values():
            if best:
                for name in best[1]:
                    counts[name] = counts.get(name, 0) + 1
        return sorted(counts, key=lambda n: (-counts[n], n.lower()))

    if not send_new_message(token, channel_id, make_text, reaction_names):
        raise SystemExit(1)                               # nothing was saved, so running it again is safe

    save_new_numbers(result.get("streaks"))
    print("Done in %d seconds." % (time.time() - started))


if __name__ == "__main__":
    main()
