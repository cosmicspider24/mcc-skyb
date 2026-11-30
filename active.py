import copy
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

import discord
from gql import Client, gql
from mcc_api.island import client as base_client, set_api_key

# ============================================================
#  Your token, API key and channel ID come from the same
#  GitHub secrets your Top 10 bot already uses. Nothing to fill in here.
# ============================================================
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.txt")     # only used if you run this on your own PC
PLAYERS_FILE = os.path.join(HERE, "players.txt")   # the usernames to check
STATE_FILE = os.path.join(HERE, "state.json")      # the bot's notes between runs

# ============================================================
#  SETTINGS (you can leave these alone)
# ============================================================
STAT_KEY = "sky_battle_quads_players_killed"    # daily kills
GAMES_KEY = "sky_battle_quads_games_played"     # lifetime games

# Players whose lifetime kills-per-game is ABOVE this number get a bold name and a star.
GOLD_ABOVE = 3

TITLE = "Sky Battle Quads - Active Players"

BATCH_SIZE = 50            # players per request
PARALLEL_REQUESTS = 2      # requests sent at the same time (the API refused 4)
PAUSE_SECONDS = 2          # small wait after each request
TIME_BUDGET_MINUTES = 15   # stop looking players up after this long
RATIO_REFRESH_HOURS = 24   # how often to re-check a player's lifetime kills per game

GOLD_EMOJI = "\U0001F31F"   # the star shown after players above GOLD_ABOVE (their name is also bold)
LEGACY_EMOJI_NAME = "legacy"   # the server emoji shown for players who have their own emoji
TEXT_BUDGET = 3900         # keeps the message under Discord's size limit
# ============================================================


def read_config_file():
    values = {}
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    values[key.strip()] = value.strip().strip('"').strip("'")
    return values


CONFIG = read_config_file()


def setting(name):
    return os.getenv(name) or CONFIG.get(name, "")


def to_int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return 0


# ------------------------------------------------------------
#  Talking to the MCC Island API
# ------------------------------------------------------------
def run_query(text):
    """Send a request. Waits and retries if the API says 'slow down' or times out."""
    for attempt in range(1, 4):
        try:
            transport = copy.copy(base_client.transport)
            transport.timeout = 150
            return Client(transport=transport).execute(gql(text))
        except Exception as error:
            message = str(error)
            retry = any(code in message for code in ("429", "502", "503", "504")) \
                or "timed out" in message.lower()
            if retry and attempt < 3:
                wait = 20 * attempt
                print("API trouble (%s). Waiting %d seconds..." % (message[:60], wait))
                time.sleep(wait)
                continue
            raise


def fetch_leaderboard():
    """Today's top ~100 for quads kills. Returns {lowercase name: (name, kills)}."""
    found = {}
    offset = 0
    highest_rank = 0
    while offset < 300:
        text = (
            'query {\n'
            '  statistic(key: "%s") {\n'
            '    leaderboard(amount: 50, offset: %d, rotation: DAILY) {\n'
            '      rank\n'
            '      value\n'
            '      player {\n'
            '        username\n'
            '      }\n'
            '    }\n'
            '  }\n'
            '}'
        ) % (STAT_KEY, offset)
        data = run_query(text)
        stat = data.get("statistic") or {}
        rows = stat.get("leaderboard") or []
        if not rows:
            break
        top_rank = max(row["rank"] for row in rows)
        if top_rank <= highest_rank:
            break  # the API repeated its last page, so this is the end
        highest_rank = top_rank
        for row in rows:
            player = row.get("player")
            if player and player.get("username"):
                name = player["username"]
                found[name.lower()] = (name, row["value"])
        offset += len(rows)
        time.sleep(PAUSE_SECONDS)
    return found


def daily_query(batch):
    parts = []
    for i, name in enumerate(batch):
        parts.append(
            'p%d: playerByUsername(username: "%s") '
            '{ statistics { rotationValue(rotation: DAILY, statisticKey: "%s") } }'
            % (i, name, STAT_KEY)
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def lifetime_query(batch):
    parts = []
    for i, name in enumerate(batch):
        parts.append(
            'p%d: playerByUsername(username: "%s") { statistics { '
            'kills: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'games: rotationValue(rotation: LIFETIME, statisticKey: "%s") } }'
            % (i, name, STAT_KEY, GAMES_KEY)
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def parse_daily(player):
    stats = player.get("statistics")
    if not stats:
        return None  # stats hidden (or player not found): nothing to read
    value = stats.get("rotationValue")
    # Visible stats but no daily number yet means no kills so far today.
    return 0 if value is None else value


def parse_ratio(player):
    stats = player.get("statistics") or {}
    kills = stats.get("kills")
    games = stats.get("games")
    if kills is not None and games:
        return round(kills / games, 3)
    return None


def run_batches(names, make_query, parse, deadline):
    """Look players up in groups. Returns {lowercase name: parsed result}."""
    batches = [names[i:i + BATCH_SIZE] for i in range(0, len(names), BATCH_SIZE)]

    def work(batch):
        if time.time() > deadline:
            return {}
        try:
            data = run_query(make_query(batch))
        except Exception as error:
            print("One group of lookups failed, skipping it:", str(error)[:150])
            return {}
        time.sleep(PAUSE_SECONDS)
        results = {}
        for i, name in enumerate(batch):
            player = data.get("p%d" % i)
            if player:
                results[name.lower()] = parse(player)
        return results

    merged = {}
    with ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS) as pool:
        for part in pool.map(work, batches):
            merged.update(part)
    return merged


# ------------------------------------------------------------
#  Notes between runs (state.json) and the player list
# ------------------------------------------------------------
def read_player_file():
    if not os.path.exists(PLAYERS_FILE):
        return []
    with open(PLAYERS_FILE, "r", encoding="utf-8") as f:
        text = f.read()
    names = re.split(r"[,\s]+", text)
    return [n for n in names if re.fullmatch(r"[A-Za-z0-9_]{1,16}", n)]


def add_players_to_file(new_names):
    """Add newly found players to the end of players.txt (same comma style)."""
    text = ""
    if os.path.exists(PLAYERS_FILE):
        with open(PLAYERS_FILE, "r", encoding="utf-8") as f:
            text = f.read()
    text = text.rstrip(", \r\n\t")
    addition = ", ".join(new_names)
    text = (text + ", " + addition) if text else addition
    with open(PLAYERS_FILE, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print("Added to players.txt:", len(new_names))


def load_state():
    state = {}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = {}
    for key in ("kills", "ratios", "discovered"):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    return state


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, separators=(",", ":"))


# ------------------------------------------------------------
#  The Discord message
# ------------------------------------------------------------
def build_description(active, names, gold, emoji_map):
    legacy = emoji_map.get(LEGACY_EMOJI_NAME, "")

    pieces = []
    used = 0
    for lower in active:
        name = names.get(lower, lower)
        # Escape Discord's formatting characters (like _ and *) so names can't break the text
        shown = discord.utils.escape_markdown(name)
        is_gold = lower in gold
        is_legacy = lower != LEGACY_EMOJI_NAME and lower in emoji_map   # has their own server emoji
        if is_gold or is_legacy:
            shown = "**" + shown + "**"                # gold and legacy players are bold
        extras = []
        if is_gold:
            extras.append(GOLD_EMOJI)                  # the star always comes first
        if is_legacy and legacy:
            extras.append(legacy)
        if extras:
            shown += " " + " ".join(extras)
        cost = len(shown) + 2
        if used + cost > TEXT_BUDGET:
            break
        pieces.append(shown)
        used += cost

    if pieces:
        body = ", ".join(pieces)
        if len(active) > len(pieces):
            body += "\n...and %d more" % (len(active) - len(pieces))
    else:
        body = "Nobody notable is active."

    return body + "\n\nUpdated <t:%d:R>." % int(time.time())


def post_to_discord(token, channel_id, make_embed):
    """Connect, build the message (it needs the server's emojis), then post or edit it."""
    outcome = {"ok": False}
    bot = discord.Client(intents=discord.Intents.default())

    @bot.event
    async def on_ready():
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)

            # Look up the server's emojis by name (an emoji named Lessiplay matches player Lessiplay)
            emoji_map = {}
            guild = getattr(channel, "guild", None)
            if guild is not None:
                for emoji in guild.emojis:
                    if emoji.available:
                        emoji_map[emoji.name.lower()] = str(emoji)
            if LEGACY_EMOJI_NAME not in emoji_map:
                print("Warning: no server emoji named %s was found." % LEGACY_EMOJI_NAME)

            embed = make_embed(emoji_map)

            target = None
            if hasattr(channel, "history"):
                async for message in channel.history(limit=100):
                    if (
                        message.author.id == bot.user.id
                        and any(e.title == TITLE for e in message.embeds)
                    ):
                        target = message
                        break
            if target:
                await target.edit(embeds=[embed])
                print("Edited the existing active players message.")
            else:
                await channel.send(embed=embed)
                print("Posted a new active players message.")
            outcome["ok"] = True
        except Exception as error:
            print("Could not post to Discord:", repr(error))
        finally:
            await bot.close()

    bot.run(token)
    return outcome["ok"]


# ------------------------------------------------------------
#  Putting it all together
# ------------------------------------------------------------
def main():
    token = setting("DISCORD_TOKEN")
    api_key = setting("MCC_API_KEY")
    channel_id = to_int(setting("CHANNEL_ID"))
    if not token or not api_key or not channel_id:
        print("Missing DISCORD_TOKEN, MCC_API_KEY or CHANNEL_ID.")
        raise SystemExit(1)
    set_api_key(api_key)

    started = time.time()
    deadline = started + TIME_BUDGET_MINUTES * 60
    state = load_state()
    old_kills = state["kills"]

    # 1. Work out which players to check
    names = dict(state["discovered"])              # lowercase -> spelling
    for name in read_player_file():
        names[name.lower()] = name
    try:
        board = fetch_leaderboard()
    except Exception as error:
        print("Could not read the leaderboard (carrying on without it):", str(error)[:150])
        board = {}
    for lower, (display, _value) in board.items():
        names[lower] = display
    print("Players to check:", len(names))

    # 2. Look up everyone's daily kills
    fresh = run_batches(list(names.values()), daily_query, parse_daily, deadline)
    stats_on = {n for n, v in fresh.items() if v is not None}   # these players really have stats on
    for lower, (_display, value) in board.items():
        if fresh.get(lower) is None:
            fresh[lower] = value          # the leaderboard shows the top 10 even with stats hidden
    fresh = {n: v for n, v in fresh.items() if v is not None}
    print("Got daily kills for:", len(fresh))
    if not fresh:
        print("No data came back, so I'm not posting this time.")
        raise SystemExit(1)

    # 3. Did the daily reset happen? (lots of kill counts dropped)
    compared = [n for n in fresh if old_kills.get(n, 0) > 0]
    dropped = [n for n in compared if fresh[n] < old_kills[n]]
    reset = len(dropped) >= max(5, len(compared) // 5)
    if reset:
        print("Daily reset detected - starting fresh.")
        old_kills = {}
        discovered = {}
    else:
        discovered = dict(state["discovered"])
    for lower, (display, _value) in board.items():
        discovered[lower] = display

    # 4. Who is active? (their kills went up since the last check)
    active = [n for n, v in fresh.items() if n in old_kills and v > old_kills[n]]
    active.sort(key=lambda n: fresh[n], reverse=True)
    print("Active players:", len(active))

    # 5. Gold: look up lifetime kills per game for active players we don't know yet
    ratios = state["ratios"]
    now = time.time()
    stale = [
        names[n] for n in active
        if n not in ratios or now - ratios[n].get("t", 0) > RATIO_REFRESH_HOURS * 3600
    ]
    if stale:
        print("Looking up lifetime kills per game for:", len(stale))
        got = run_batches(stale, lifetime_query, parse_ratio, started + (TIME_BUDGET_MINUTES + 3) * 60)
        for lower, kpg in got.items():
            ratios[lower] = {"kpg": kpg, "t": now}
    gold = {
        n for n in active
        if (ratios.get(n) or {}).get("kpg") is not None and ratios[n]["kpg"] > GOLD_ABOVE
    }
    print("Gold players:", len(gold))

    # 6. Post the message
    def make_embed(emoji_map):
        return discord.Embed(
            title=TITLE,
            description=build_description(active, names, gold, emoji_map),
            color=0x00E5FF,
        )

    if not post_to_discord(token, channel_id, make_embed):
        raise SystemExit(1)

    # 7. Only after a successful post, save the notes for next time
    new_kills = {}
    for n in names:
        if n in fresh:
            new_kills[n] = fresh[n]
        elif n in old_kills:
            new_kills[n] = old_kills[n]
    save_state({
        "kills": new_kills,
        "ratios": {n: r for n, r in ratios.items() if n in names},
        "discovered": discovered,
        "updated": int(time.time()),
    })

    # 8. Add newly found players (with stats on) to players.txt
    listed = {n.lower() for n in read_player_file()}
    new_players = [display for lower, (display, _v) in board.items()
                   if lower in stats_on and lower not in listed]
    if new_players:
        add_players_to_file(new_players)
    print("Done in %d seconds." % (time.time() - started))


if __name__ == "__main__":
    main()
