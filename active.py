import copy
import json
import os
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from gql import Client, gql
from mcc_api.island import client as base_client, set_api_key

# ============================================================
#  Your token, API key and channel ID come from the same
#  GitHub secrets your Top 10 bot already uses. Nothing to fill in here.
# ============================================================
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.txt")     # only used if you run this on your own PC
PLAYERS_FILE = os.path.join(HERE, "players.txt")   # usernames waiting to be turned into UUIDs
PLAYERS_JSON = os.path.join(HERE, "players.json")  # the player list: permanent UUID -> current username
STATE_FILE = os.path.join(HERE, "state.json")      # the bot's notes between runs
ACTIVE_DAYS_FILE = os.path.join(HERE, "active_days.json")   # who played each day (read by the Daily Highlights bot)

# ============================================================
#  SETTINGS (you can leave these alone)
# ============================================================
STAT_KEY = "sky_battle_quads_players_killed"    # daily kills
GAMES_KEY = "sky_battle_quads_games_played"     # lifetime games
SKY_LORD_KEY = "sky_battle_quads_sky_lord"      # lifetime Sky Lords (games with 10+ kills)
TEAM_CRUSHER_KEY = "sky_battle_quads_team_crusher"   # lifetime Team Crushers
WINS_KEY = "sky_battle_quads_survival_first_place"   # lifetime 1st place finishes (wins)
FALLEN_KEY = "sky_battle_quads_fallen_warrior"       # lifetime Fallen Warriors
ASSISTS_KEY = "sky_battle_quads_player_kills_assisted"   # lifetime kill assists
COFFIN_KEY = "sky_battle_quads_creeper_coffin"           # lifetime creeper coffins
FEAST_KEY = "sky_battle_quads_personal_feast"            # lifetime personal feasts
CHESTS_KEY = "sky_battle_quads_chests_looted"            # lifetime chests looted
GOLDEN_KEY = "sky_battle_quads_golden_chests_looted"     # lifetime golden chests looted
BLOCKS_KEY = "sky_battle_quads_blocks_placed"            # lifetime blocks placed
NY = ZoneInfo("America/New_York")                        # the daily reset is at 5:00am New York time
RESET_HOUR = 5

# Lifetime kills-per-game tiers (above the number, not equal to it):
# The little red star (below the red star, above the purple one) needs BOTH of these:
LITTLE_RED_KDR = 5              # lifetime kills divided by deaths (deaths = games played minus 1st place finishes): this or higher
LITTLE_RED_SKY_LORDS = 100      # lifetime Sky Lords: this or more

# A player gets the star if they meet ANY ONE of its three numbers (this many or more):
STAR_KPG = 2                    # lifetime kills per game
STAR_SKY_LORDS = 20             # lifetime Sky Lords
STAR_TEAM_CRUSHERS = 200        # lifetime Team Crushers (aces)
# ...and the purple star (it replaces the normal star) with ANY ONE of these:
PURPLE_STAR_KPG = 2.75
PURPLE_STAR_SKY_LORDS = 75
PURPLE_STAR_TEAM_CRUSHERS = 500

# The Red_Star needs ALL THREE of these at once (it replaces the purple star):
RED_STAR_KPG = 3.25             # lifetime kills per game: this or higher
RED_STAR_SKY_LORDS = 150        # lifetime Sky Lords: this or more
RED_STAR_TEAM_CRUSHERS = 750    # lifetime Team Crushers: MORE than this

# Emojis for what happened since the last check (Active Players list only).
# Each list is (how many gained since the last check, emoji name). A player gets ONLY the highest one they reach.
# If the highest one's emoji is missing from the server, the next one down is used.
KILLS_TIERS = [(50, "50kills")]                                        # kills gained (shown next to the fire emoji too)
ACE_TIERS = [(1, "ace"), (2, "2_aces"), (3, "3_aces"), (4, "4_aces"), (5, "5_aces")]                 # Team Crushers gained
SKY_LORD_TIERS = [(1, "skylord"), (2, "2_skylords"), (3, "3_skylords"), (4, "4_skylords"), (5, "5_skylords")]
FALLEN_TIERS = [(1, "fallenwarrior"), (2, "2_fallenwarriors"), (3, "3_fallenwarriors"), (4, "4_fallenwarriors"), (5, "5_fallenwarriors")]
WINS_TIERS = [(3, "3wins"), (5, "5wins")]                              # 1st place finishes gained
ASSISTS_TIERS = [(10, "10assists"), (20, "20assists")]
COFFIN_TIERS = [(5, "5_creepercoffins")]                               # creeper coffins gained
FEAST_TIERS = [(1, "personalfeast")]                                   # personal feasts gained
CHEST_TIERS = [(50, "50chests")]                                       # chests looted
GOLDEN_TIERS = [(3, "3goldchests")]                                    # golden chests looted
BLOCKS_TIERS = [(1000, "1000blocksplaced")]                            # blocks placed

# Two messages: Active Players and Active Public Parties. Neither has a box title: each starts with its own heading line.
HEADING_MARK = "### "                                   # the heading style (### = bold and a little bigger; use "" for plain text, or "**" style by changing heading_line)
PLAYERS_HEADING = "Sky Battle - Active Players"
PARTIES_HEADING = "Sky Battle - Active Public Parties"
TITLE_ICON_NAME = "skybattle"                           # the server emoji shown before and after each heading (if it is missing, the headings have no icon)
LEGACY_TITLE = "Sky Battle Quads - Active Players"      # the old players message (it had this as its box title): it is edited into the new one
LEGACY_PARTY_TITLES = ("Sky Battle Quads - Active Public Parties", "Sky Battle Quads - Active Parties")   # the old parties messages

BATCH_SIZE = 50             # players per request
LIFETIME_BATCH_SIZE = 9     # players per request for lifetime stats (12 stats each, so smaller groups)
PARALLEL_REQUESTS = 2       # requests sent at the same time (the API refused 4)
PAUSE_SECONDS = 2           # small wait after each request
RESOLVE_BUDGET_MINUTES = 8  # most time spent turning usernames into UUIDs in one run
TIME_BUDGET_MINUTES = 15    # stop looking players up after this long (counted from the start)
RATIO_REFRESH_HOURS = 24    # how often to re-check a player's lifetime kills per game

STAR_EMOJI = "\U0001F31F"   # the normal star
FIRE_EMOJI = "\U0001F525"   # normal fire: only used if the Fire_Blue server emoji is missing
FIRE_BLUE_EMOJI_NAME = "bestkiller"       # name of the server emoji that goes after the player(s) who gained the most kills since the last check
STAR_EMOJI_NAME = "2kpg_or_20skylord_or_200aces"                 # name of the server emoji for the normal star (if it is missing, the plain star emoji is used)
LITTLE_RED_EMOJI_NAME = "5kdr_100skylord"   # name of the server emoji for the little red star (if it is missing, the purple star is used)
PURPLE_STAR_EMOJI_NAME = "2pt75kpg_or_75skylord_or_500aces"   # name of the server emoji for the purple star (if it is missing, the normal star is used)
RED_STAR_EMOJI_NAME = "3pt25kpg_150skylord_750aces"         # name of the server emoji for the red star (if it is missing, the purple star is used)
EMOJI_HINT = "Click/tap on the emojis to see what they mean."   # shown above the Updated line when players are listed
TEXT_BUDGET = 3800          # most characters for the players list (Discord's limit for one message is 4096; the rest is kept for the heading and the lines under the list)
PARTY_BUDGET = 3800         # most characters for the parties list (it has its own message)
GLUE = "\u00a0"             # a space that never breaks across lines: keeps a name and its emojis together
SEPARATOR = GLUE + "| "     # goes between names (a space on both sides so two pipes never touch: Discord turns || into a spoiler; the pipe stays on the line of the name before it)
# ============================================================

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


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


def clean_uuid(text):
    """Returns the UUID in lowercase if it looks like one, otherwise an empty string."""
    text = str(text or "").strip().lower()
    return text if UUID_RE.match(text) else ""


# ------------------------------------------------------------
#  Talking to the MCC Island API
# ------------------------------------------------------------
# The optional second API key (a friend's). It only helps with the lookups in run_batches: the work is shared between
# the two keys so it goes about twice as fast. If it is missing or stops working, the first key does everything.
SECOND = {"transport": None, "bad": False}


def setup_second_key(first_key, second_key):
    """Prepares the second key. Returns True if it will be used."""
    if not second_key or second_key == first_key:
        return False
    try:
        transport = copy.copy(base_client.transport)
        headers = dict(getattr(transport, "headers", None) or {})
        replaced = [name for name, value in list(headers.items()) if value == first_key]
        for name in replaced:
            headers[name] = second_key
        if not replaced:
            print("Second API key: could not find where the first key is set, so the second key is NOT used this run.")
            return False
        transport.headers = headers
        SECOND["transport"] = transport
        SECOND["bad"] = False
        return True
    except Exception as error:
        print("Second API key: could not set it up (%s), so it is NOT used this run." % str(error)[:100])
        return False


def run_query(text, key=0):
    """Send a request. Waits and retries if the API says 'slow down' or times out.
    key 0 = the first API key, key 1 = the second one."""
    for attempt in range(1, 4):
        try:
            transport = copy.copy(SECOND["transport"] if key == 1 else base_client.transport)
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
    """Today's top ~100 for quads kills. Returns {uuid: (username, kills)}."""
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
            '        uuid\n'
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
            uuid = clean_uuid(player.get("uuid")) if player else ""
            if uuid:
                found[uuid] = (player.get("username") or uuid, row["value"])
        offset += len(rows)
        time.sleep(PAUSE_SECONDS)
    return found


def resolve_query(batch):
    """Look players up by username to find their UUID."""
    parts = []
    for i, name in enumerate(batch):
        parts.append(
            'p%d: playerByUsername(username: "%s") { uuid username }' % (i, name)
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def daily_query(batch):
    """Look players up by UUID for their daily kills (and their current username)."""
    parts = []
    for i, uuid in enumerate(batch):
        parts.append(
            'p%d: player(uuid: "%s") { username statistics { '
            'rotationValue(rotation: DAILY, statisticKey: "%s") } }'
            % (i, uuid, STAT_KEY)
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def lifetime_query(batch):
    parts = []
    for i, uuid in enumerate(batch):
        parts.append(
            'p%d: player(uuid: "%s") { statistics { '
            'kills: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'games: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'lords: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'crushers: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'wins: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'fallen: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'assists: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'coffins: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'feasts: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'chests: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'golden: rotationValue(rotation: LIFETIME, statisticKey: "%s") '
            'blocks: rotationValue(rotation: LIFETIME, statisticKey: "%s") } }'
            % (i, uuid, STAT_KEY, GAMES_KEY, SKY_LORD_KEY, TEAM_CRUSHER_KEY,
               WINS_KEY, FALLEN_KEY, ASSISTS_KEY, COFFIN_KEY, FEAST_KEY,
               CHESTS_KEY, GOLDEN_KEY, BLOCKS_KEY)
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def parse_identity(player):
    return clean_uuid(player.get("uuid")), player.get("username")


def parse_daily(player):
    stats = player.get("statistics")
    if not stats:
        value = None  # stats hidden: nothing to read
    else:
        value = stats.get("rotationValue")
        if value is None:
            value = 0  # visible stats but no daily number yet means no kills so far today
    return {"name": player.get("username"), "value": value}


def parse_ratio(player):
    """Lifetime numbers: kills per game, Sky Lords and Team Crushers (None where unknown)."""
    stats = player.get("statistics") or {}
    kills = stats.get("kills")
    games = stats.get("games")
    kpg = round(kills / games, 3) if (kills is not None and games) else None
    wins = stats.get("wins")
    deaths = (games - wins) if (games is not None and wins is not None) else None   # a game that is not a win counts as a death
    kdr = round(kills / deaths, 3) if (kills is not None and deaths is not None and deaths > 0) else None
    return {"kpg": kpg, "kdr": kdr, "sl": stats.get("lords"), "tc": stats.get("crushers"),
            "w": stats.get("wins"), "fw": stats.get("fallen"), "as": stats.get("assists"),
            "cc": stats.get("coffins"), "pf": stats.get("feasts"), "ch": stats.get("chests"),
            "gc": stats.get("golden"), "bp": stats.get("blocks")}


def lifetime_entry(info, now):
    """What gets saved for a player between runs."""
    return {"kpg": info["kpg"], "kdr": info["kdr"], "sl": info["sl"], "tc": info["tc"],
            "w": info["w"], "fw": info["fw"], "as": info["as"],
            "cc": info["cc"], "pf": info["pf"], "ch": info["ch"], "gc": info["gc"], "bp": info["bp"], "t": now}


def party_query(batch):
    """Look players up by UUID for their party (only visible if they have the 'social' setting on)."""
    parts = []
    for i, uuid in enumerate(batch):
        parts.append(
            'p%d: player(uuid: "%s") { social { party { active '
            'leader { uuid username } members { uuid username } } } }' % (i, uuid)
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def parse_party(player):
    """Returns {"visible": bool, "party": None or {"leader": (uuid, name), "members": [(uuid, name), ...]}}"""
    social = player.get("social")
    if not social:
        return {"visible": False, "party": None}     # social setting is off
    party = social.get("party")
    if not party or not party.get("active"):
        return {"visible": True, "party": None}      # not in a party right now

    def pair(person):
        if not person:
            return None
        name = person.get("username") or "?"
        return (clean_uuid(person.get("uuid")) or name.lower(), name)

    leader = pair(party.get("leader"))
    members = [pair(m) for m in (party.get("members") or []) if m]
    if leader and leader[0] not in {m[0] for m in members}:
        members.insert(0, leader)
    if len(members) < 2:
        return {"visible": True, "party": None}      # a party of one isn't worth listing
    return {"visible": True, "party": {"leader": leader, "members": members}}


def run_batches(items, make_query, parse, deadline, size=BATCH_SIZE):
    """Look things up in groups. Returns {lowercase item: parsed result}.
    With a second API key, two sets of workers (2 per key) take groups from the same pile at the same time."""
    batches = [items[i:i + size] for i in range(0, len(items), size)]
    todo = queue.Queue()
    for batch in batches:
        todo.put(batch)
    merged = {}
    lock = threading.Lock()

    def do_batch(batch, key):
        if time.time() > deadline:
            return
        data = run_query(make_query(batch), key)
        time.sleep(PAUSE_SECONDS)
        results = {}
        for i, item in enumerate(batch):
            player = data.get("p%d" % i)
            if player:
                results[item.lower()] = parse(player)
        with lock:
            merged.update(results)

    def worker(key):
        while True:
            if key == 1 and SECOND["bad"]:
                return
            try:
                batch = todo.get_nowait()
            except queue.Empty:
                return
            try:
                do_batch(batch, key)
            except Exception as error:
                if key == 1:
                    # the second key failed: stop using it for this run and let the first key do this group
                    print("Second API key failed (%s). Using only the first key for the rest of this run." % str(error)[:100])
                    SECOND["bad"] = True
                    todo.put(batch)
                    return
                print("One group of lookups failed, skipping it:", str(error)[:150])

    keys = [0] * PARALLEL_REQUESTS
    if SECOND["transport"] is not None and not SECOND["bad"]:
        keys += [1] * PARALLEL_REQUESTS
    threads = [threading.Thread(target=worker, args=(key,)) for key in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    worker(0)        # any group the second key gave back after the first key's workers had finished
    return merged


# ------------------------------------------------------------
#  Who played each day (for the Daily Highlights bot)
#  A "day" runs from 5:00am to 5:00am New York time and is named after the date it STARTED.
# ------------------------------------------------------------
def day_label(moment):
    """The date a day started on, for any moment in time (a datetime with a time zone)."""
    return (moment.astimezone(NY) - timedelta(hours=RESET_HOUR)).date()


def load_active_days():
    """active_days.json: {"days": {"2026-12-20": {"played": [uuid, ...], "flagged": [uuid, ...]}}}"""
    data = {}
    if os.path.exists(ACTIVE_DAYS_FILE):
        try:
            with open(ACTIVE_DAYS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    if not isinstance(data.get("days"), dict):
        data["days"] = {}
    return data


def save_active_days(data):
    keep = sorted(data["days"])[-3:]                       # only the newest three days are kept
    data["days"] = {label: data["days"][label] for label in keep}
    with open(ACTIVE_DAYS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))


# ------------------------------------------------------------
#  The player list and the notes between runs
# ------------------------------------------------------------
def read_player_file():
    """Usernames (and any UUIDs) waiting in players.txt. Returns (usernames, uuids)."""
    if not os.path.exists(PLAYERS_FILE):
        return [], []
    with open(PLAYERS_FILE, "r", encoding="utf-8") as f:
        text = f.read()
    usernames = []
    uuids = []
    seen = set()
    for token in re.split(r"[,\s]+", text):
        if token.lower() in seen:
            continue                      # the same name (or UUID) twice: keep only one
        if clean_uuid(token):
            seen.add(token.lower())
            uuids.append(clean_uuid(token))
        elif re.fullmatch(r"[A-Za-z0-9_]{1,16}", token):
            seen.add(token.lower())
            usernames.append(token)
    return usernames, uuids


def write_player_file(names):
    with open(PLAYERS_FILE, "w", encoding="utf-8") as f:
        f.write((", ".join(names) + "\n") if names else "")


def load_players():
    """players.json: {uuid: last known username}"""
    players = {}
    if os.path.exists(PLAYERS_JSON):
        try:
            with open(PLAYERS_JSON, "r", encoding="utf-8") as f:
                raw = json.load(f)
            for key, value in raw.items():
                if clean_uuid(key):
                    players[clean_uuid(key)] = str(value)
        except Exception:
            players = {}
    return players


def save_players(players):
    ordered = dict(sorted(players.items(), key=lambda kv: (kv[1].lower(), kv[0])))
    with open(PLAYERS_JSON, "w", encoding="utf-8") as f:
        json.dump(ordered, f, indent=1)
        f.write("\n")


def load_state():
    state = {}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = {}
    for key in ("kills", "ratios"):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    state.pop("discovered", None)   # older versions kept names here; no longer needed
    return state


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, separators=(",", ":"))


def migrate_state(state, name_to_uuid, players):
    """Older notes were saved under usernames. Move them over to UUIDs."""
    by_name = {name.lower(): uuid for uuid, name in players.items()}
    by_name.update(name_to_uuid)
    for section in ("kills", "ratios"):
        converted = {}
        for key, value in state[section].items():
            uuid = clean_uuid(key) or by_name.get(str(key).lower())
            if uuid:
                converted[uuid] = value
        state[section] = converted


# ------------------------------------------------------------
#  The Discord message
# ------------------------------------------------------------
def star_for(ratio_info, emoji_map):
    """Which star a player gets, from their lifetime numbers ('' for none)."""
    info = ratio_info or {}
    kpg = info.get("kpg")
    lords = info.get("sl")
    crushers = info.get("tc")
    kdr = info.get("kdr")

    def reached(kpg_needed, lords_needed, crushers_needed):
        # ANY ONE of the three is enough (a missing number just doesn't count)
        return ((kpg is not None and kpg >= kpg_needed)
                or (lords is not None and lords >= lords_needed)
                or (crushers is not None and crushers >= crushers_needed))

    # Red star: ALL THREE at once
    if (kpg is not None and kpg >= RED_STAR_KPG
            and lords is not None and lords >= RED_STAR_SKY_LORDS
            and crushers is not None and crushers > RED_STAR_TEAM_CRUSHERS):
        return emoji_map.get(RED_STAR_EMOJI_NAME, emoji_map.get(PURPLE_STAR_EMOJI_NAME, emoji_map.get(STAR_EMOJI_NAME, STAR_EMOJI)))
    # Little red star: BOTH of these
    if kdr is not None and kdr >= LITTLE_RED_KDR and lords is not None and lords >= LITTLE_RED_SKY_LORDS:
        return emoji_map.get(LITTLE_RED_EMOJI_NAME, emoji_map.get(PURPLE_STAR_EMOJI_NAME, emoji_map.get(STAR_EMOJI_NAME, STAR_EMOJI)))
    if reached(PURPLE_STAR_KPG, PURPLE_STAR_SKY_LORDS, PURPLE_STAR_TEAM_CRUSHERS):
        return emoji_map.get(PURPLE_STAR_EMOJI_NAME, emoji_map.get(STAR_EMOJI_NAME, STAR_EMOJI))
    if reached(STAR_KPG, STAR_SKY_LORDS, STAR_TEAM_CRUSHERS):
        return emoji_map.get(STAR_EMOJI_NAME, STAR_EMOJI)
    return ""


def extras_for(uuid, emoji_map, badges):
    """Emojis for what a player got since the last check ('' for none).
    badges = [(tiers, {player: amount gained}), ...] in the order they are shown."""
    text = ""
    for tiers, gained in badges:
        amount = gained.get(uuid, 0)
        for needed, emoji_name in reversed(tiers):          # highest tier first
            if amount >= needed and emoji_map.get(emoji_name):
                text += GLUE + emoji_map[emoji_name]
                break
    return text


def heading_line(text, emoji_map=None):
    icon = (emoji_map or {}).get(TITLE_ICON_NAME, "")
    if icon:
        return "%s%s %s %s" % (HEADING_MARK, icon, text, icon)
    return HEADING_MARK + text


def first_line(embed):
    return (embed.description or "").split("\n", 1)[0]


def is_players_message(embed):
    """The Active Players message: new style (starts with the players heading) or the old one (had the old box title)."""
    if embed.title == LEGACY_TITLE:
        return True
    line = first_line(embed)
    return line.startswith(HEADING_MARK) and PLAYERS_HEADING in line


def is_parties_message(embed):
    """The Active Public Parties message: new style (starts with the parties heading) or the old ones (had an old box title)."""
    if embed.title in LEGACY_PARTY_TITLES:
        return True
    line = first_line(embed)
    return line.startswith(HEADING_MARK) and PARTIES_HEADING in line and PLAYERS_HEADING not in line


def our_kind(embed):
    """'players', 'parties' or None."""
    if is_players_message(embed):
        return "players"
    if is_parties_message(embed):
        return "parties"
    return None


def players_section(active, names, ratios, emoji_map, fire=(), badges=(), budget=TEXT_BUDGET):
    """The list of active players. Returns (text, True if anybody is listed)."""
    pieces = []
    used = 0
    for uuid in active:
        name = names.get(uuid, uuid)
        # Escape Discord's formatting characters (like _ and *) so names can't break the text
        shown = discord.utils.escape_markdown(name)
        star = star_for(ratios.get(uuid), emoji_map)
        if star:
            shown = "**" + shown + "**" + GLUE + star   # starred players are bold, with their star after the name
        if uuid in fire:
            shown += GLUE + emoji_map.get(FIRE_BLUE_EMOJI_NAME, FIRE_EMOJI)   # the biggest gain since the last check (after the star)
        shown += extras_for(uuid, emoji_map, badges)                        # then the badge emojis
        cost = len(shown) + len(SEPARATOR)
        if used + cost > budget:
            break
        pieces.append(shown)
        used += cost

    if pieces:
        body = SEPARATOR.join(pieces)
        if len(active) > len(pieces):
            body += "\n...and %d more" % (len(active) - len(pieces))
        return body, True
    return "Nobody notable is active.", False


def build_description(active, names, ratios, emoji_map, fire=(), badges=()):
    """The Active Players message: heading, the list, the hint, and the Updated line."""
    players_text, any_players = players_section(active, names, ratios, emoji_map, fire, badges)
    text = heading_line(PLAYERS_HEADING, emoji_map) + "\n" + players_text
    if any_players:
        text += "\n\n" + EMOJI_HINT
        text += "\n"                                # no blank line between the hint and the Updated line
    else:
        text += "\n\n"
    return text + "Updated <t:%d:R>." % int(time.time())


def find_parties(active, deadline):
    """Ask about the parties of the active players. Returns (parties, answered, visible)."""
    results = run_batches(active, party_query, parse_party, deadline)
    parties = {}
    visible = 0
    for info in results.values():
        if not info["visible"]:
            continue
        visible += 1
        party = info["party"]
        if not party:
            continue
        leader = party["leader"]
        key = leader[0] if leader else min(m[0] for m in party["members"])
        known = parties.get(key)
        if known is None or len(party["members"]) > len(known["members"]):
            parties[key] = party                   # two active players in one party are listed once
    return parties, len(results), visible


def party_section(parties, ratios, emoji_map):
    """Just the list of parties (no heading)."""
    ordered = sorted(
        parties.values(),
        key=lambda p: (-len(p["members"]), (p["leader"][1] if p["leader"] else "").lower()),
    )
    lines = []
    used = 0
    for party in ordered:
        leader_id = party["leader"][0] if party["leader"] else None
        members = sorted(party["members"], key=lambda m: (m[0] != leader_id, m[1].lower()))
        # plain names, leader first; escape Discord's formatting characters so names can't break the text
        shown = []
        for uuid, name in members:
            text = discord.utils.escape_markdown(name)
            star = star_for(ratios.get(uuid), emoji_map)
            shown.append("**" + text + "**" + GLUE + star if star else text)   # starred players are bold, like in the Active Players list (stars only, no other emojis)
        line = "- " + SEPARATOR.join(shown)
        cost = len(line) + 1
        if used + cost > PARTY_BUDGET:
            break
        lines.append(line)
        used += cost

    if lines:
        body = "\n".join(lines)
        if len(ordered) > len(lines):
            body += "\n...and %d more" % (len(ordered) - len(lines))
    else:
        body = "No public parties available."
    return body


def build_party_description(parties, ratios, emoji_map):
    """The Active Public Parties message: heading, the list, and the Updated line."""
    return (heading_line(PARTIES_HEADING, emoji_map) + "\n" + party_section(parties, ratios, emoji_map)
            + "\n\nUpdated <t:%d:R>." % int(time.time()))


def post_to_discord(token, channel_id, posts):
    """Connect, then post or edit each message. posts = [(kind, function that builds the embed)], kind = "players" or "parties".
    The first message is the important one; the result only says whether it worked."""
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

            # Find our earlier posts so we edit them instead of posting new ones
            existing = {}
            if hasattr(channel, "history"):
                async for message in channel.history(limit=100):
                    if message.author.id != bot.user.id:
                        continue
                    for e in message.embeds:
                        kind = our_kind(e)
                        if kind and kind not in existing:
                            existing[kind] = message

            for number, (kind, make_embed) in enumerate(posts):
                try:
                    embed = make_embed(emoji_map)
                    target = existing.get(kind)
                    if target:
                        await target.edit(embeds=[embed])
                        print("Edited the existing message:", kind)
                    else:
                        await channel.send(embed=embed)
                        print("Posted a new message:", kind)
                    if number == 0:
                        outcome["ok"] = True
                except Exception as error:
                    print("Could not post '%s': %r" % (kind, error))
                    if number == 0:
                        raise
        except Exception as error:
            print("Could not post to Discord:", repr(error))
        finally:
            await bot.close()

    bot.run(token)
    return outcome["ok"]


# ------------------------------------------------------------
#  "Checking stats..." line (added under the "Updated ... ago" line while a run is working)
# ------------------------------------------------------------
CHECKING_LINE = "Checking stats..."
CHECKING_RE = re.compile(r"\n" + re.escape(CHECKING_LINE) + r"\Z")


def mark_checking(token, channel_id):
    """Adds 'Checking stats...' under the last line of the existing posts.
    Returns {message id: (title, text without the line, color)} so it can be taken off again."""
    saved = {}
    bot = discord.Client(intents=discord.Intents.default())

    @bot.event
    async def on_ready():
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            done = set()
            async for message in channel.history(limit=100):
                if message.author.id != bot.user.id:
                    continue
                for e in message.embeds:
                    kind = our_kind(e)
                    if kind and kind not in done and e.description:
                        done.add(kind)
                        clean = CHECKING_RE.sub("", e.description)       # (also clears a line left behind by a crashed run)
                        new_text = clean + "\n" + CHECKING_LINE
                        if new_text != e.description:
                            await message.edit(embeds=[discord.Embed(title=e.title, description=new_text, color=e.color)])
                        saved[message.id] = (e.title, clean, e.color)
        except Exception as error:
            print("Could not add the 'Checking stats...' line (carrying on):", repr(error))
        finally:
            await bot.close()

    bot.run(token)
    return saved


def unmark_checking(token, channel_id, saved):
    """Takes 'Checking stats...' off any post that still has it (a post this run replaced doesn't)."""
    bot = discord.Client(intents=discord.Intents.default())

    @bot.event
    async def on_ready():
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            for message_id, (title, clean, color) in saved.items():
                try:
                    message = await channel.fetch_message(message_id)
                    current = message.embeds[0].description if message.embeds else ""
                    if current and CHECKING_RE.search(current):
                        await message.edit(embeds=[discord.Embed(title=title, description=CHECKING_RE.sub("", current), color=color)])
                except Exception as error:
                    print("Could not take the line off a post:", repr(error))
        finally:
            await bot.close()

    bot.run(token)


def main():
    token = setting("DISCORD_TOKEN")
    channel_id = to_int(setting("CHANNEL_ID"))
    saved = {}
    if token and channel_id:
        try:
            saved = mark_checking(token, channel_id)
        except Exception as error:
            print("Could not add the 'Checking stats...' line (carrying on):", repr(error))
    try:
        run_update()
    finally:
        if saved:                                        # whether the run worked or not, no post keeps the line
            try:
                unmark_checking(token, channel_id, saved)
            except Exception as error:
                print("Could not take the 'Checking stats...' line off:", repr(error))


# ------------------------------------------------------------
#  Putting it all together
# ------------------------------------------------------------
def run_update():
    token = setting("DISCORD_TOKEN")
    api_key = setting("MCC_API_KEY")
    channel_id = to_int(setting("CHANNEL_ID"))
    if not token or not api_key or not channel_id:
        print("Missing DISCORD_TOKEN, MCC_API_KEY or CHANNEL_ID.")
        raise SystemExit(1)
    set_api_key(api_key)
    using_second = setup_second_key(api_key, setting("MCC_API_KEY_2"))
    print("API keys in use: %d" % (2 if using_second else 1))

    started = time.time()
    laps = {"last": started}

    def lap(label):
        """Prints how long the part that just finished took (for the Actions log)."""
        now_ = time.time()
        print("[time] %s: %.0f seconds" % (label, now_ - laps["last"]))
        laps["last"] = now_

    deadline = started + TIME_BUDGET_MINUTES * 60
    state = load_state()
    players = load_players()                       # {uuid: last known username}

    # 0. Turn any usernames waiting in players.txt into permanent UUIDs
    pending_names, pending_uuids = read_player_file()
    for uuid in pending_uuids:
        players.setdefault(uuid, uuid)             # the real name is filled in by the lookup below
    name_to_uuid = {}
    if pending_names:
        print("Converting %d usernames to UUIDs..." % len(pending_names))
        resolved = run_batches(
            pending_names, resolve_query, parse_identity,
            started + RESOLVE_BUDGET_MINUTES * 60,
        )
        for lower_name, (uuid, username) in resolved.items():
            if uuid:
                players[uuid] = username or lower_name
                name_to_uuid[lower_name] = uuid
    if pending_names or pending_uuids:
        waiting = [n for n in pending_names if n.lower() not in name_to_uuid]
        save_players(players)
        write_player_file(waiting)
        print("Converted %d of %d usernames. Still waiting: %d"
              % (len(name_to_uuid), len(pending_names), len(waiting)))
        if waiting:
            print("Not converted yet (they may have changed their name):", ", ".join(waiting[:30]))
    migrate_state(state, name_to_uuid, players)
    old_kills = state["kills"]
    # Players we could actually READ last time. Someone whose stats were off last time can't be compared:
    # their saved numbers are old, so turning stats back on would look like a whole day of play in one check.
    # (The very first run after this was added has no list yet, so it trusts everyone once.)
    if isinstance(state.get("read"), list):
        last_read = {clean_uuid(u) for u in state["read"]}
    else:
        last_read = set(old_kills)

    # 1. Work out which players to check
    try:
        board = fetch_leaderboard()
    except Exception as error:
        print("Could not read the leaderboard (carrying on without it):", str(error)[:150])
        board = {}
    names = dict(players)                          # uuid -> username
    for uuid, (username, _value) in board.items():
        names[uuid] = username
    uuids = list(names)
    print("Players to check:", len(uuids))

    # 2. Look up everyone's daily kills (and their current username)
    looked_up = run_batches(uuids, daily_query, parse_daily, deadline)
    fresh = {}
    stats_on = set()                               # players whose stats are visible
    for uuid, info in looked_up.items():
        if info["name"]:
            names[uuid] = info["name"]
        if info["value"] is not None:
            fresh[uuid] = info["value"]
            stats_on.add(uuid)
    for uuid, (_username, value) in board.items():
        if uuid not in fresh:
            fresh[uuid] = value                    # the leaderboard shows the top 10 even with stats hidden
    print("Got daily kills for:", len(fresh))
    lap("start-up, leaderboard and daily kills sweep")
    if not fresh:
        print("No data came back, so I'm not posting this time.")
        raise SystemExit(1)

    # 3. Did anyone change their username? Keep the list up to date.
    for uuid, current in names.items():
        if uuid in players and players[uuid] != current and current != uuid:
            print("Renamed: %s -> %s" % (players[uuid], current))
            players[uuid] = current

    # 4. Did the daily reset happen? (lots of kill counts dropped)
    compared = [n for n in fresh if old_kills.get(n, 0) > 0]
    dropped = [n for n in compared if fresh[n] < old_kills[n]]
    reset = len(dropped) >= max(5, len(compared) // 5)
    if reset:
        print("Daily reset detected - starting fresh.")
        old_kills = {}

    # 5. Who is active? (their kills went up since the last check)
    active = [n for n, v in fresh.items() if n in old_kills and v > old_kills[n]]
    active.sort(key=lambda n: fresh[n], reverse=True)
    print("Active players:", len(active))
    # Players we couldn't read last time are still listed, but get no fire / kill / badge emojis this time
    # (we can't tell how much of their gain happened in the last 30 minutes), only their star.
    gains = {n: fresh[n] - old_kills[n] for n in active if n in last_read}
    top_gain = max(gains.values()) if gains else 0
    fire = {n for n, gain in gains.items() if gain == top_gain}     # a tie gives everyone tied a fire

    # 5b. Remember who played today (the Daily Highlights bot reads this list).
    # "Played" = daily kills above 0 and stats visible. "Flagged" = visible now but not readable last time
    # (back from hidden stats): the Highlights bot doesn't count them today, it only saves fresh numbers for them.
    today_label = str(day_label(datetime.now(NY)))
    active_days = load_active_days()
    today_entry = active_days["days"].setdefault(today_label, {"played": [], "flagged": []})
    played = set(today_entry.get("played", []))
    flagged = set(today_entry.get("flagged", []))
    played.update(n for n in fresh if fresh[n] > 0 and n in stats_on)
    flagged.update(n for n in fresh if n in stats_on and n not in last_read)
    today_entry["played"] = sorted(played)
    today_entry["flagged"] = sorted(flagged)
    print("Played today so far: %d | flagged (back from hidden stats): %d" % (len(played), len(flagged)))

    # 6. Stars: look up lifetime kills per game for active players we don't know yet
    ratios = state["ratios"]
    now = time.time()

    def needs_ratio(uuid):
        # also re-checked once if the saved notes are from before Sky Lords / Team Crushers were tracked
        return (uuid not in ratios or "kdr" not in ratios[uuid]
                or now - ratios[uuid].get("t", 0) > RATIO_REFRESH_HOURS * 3600)

    ratio_deadline = started + (TIME_BUDGET_MINUTES + 3) * 60
    # how much each active player gained since the last check: {saved key: {player: amount}}
    gained = {"tc": {}, "sl": {}, "fw": {}, "w": {}, "as": {}, "cc": {}, "pf": {}, "ch": {}, "gc": {}, "bp": {}}
    # Players who just came back from hidden stats get their numbers saved as a fresh starting point
    # (no badges this time), so a whole day of play can't show up as one check's worth.
    # Those who are active are looked up anyway; this also covers visible players who aren't active.
    active_set = set(active)
    returning = [n for n in fresh if n in stats_on and n not in last_read and n not in active_set]
    if active or returning:
        # Active players are re-checked every run so we can see what they got since last time
        print("Looking up lifetime stats for active players: %d (+%d just back from hidden stats)" % (len(active), len(returning)))
        got = run_batches(active + returning, lifetime_query, parse_ratio, ratio_deadline, LIFETIME_BATCH_SIZE)
        for uuid, info in got.items():
            before = ratios.get(uuid) or {}
            if uuid in last_read:
                for key, amounts in gained.items():
                    if before.get(key) is not None and info[key] is not None and info[key] > before[key]:
                        amounts[uuid] = info[key] - before[key]
            ratios[uuid] = lifetime_entry(info, now)
        print("Players with new Team Crushers: %d | Sky Lords: %d | Fallen Warriors: %d | wins: %d | assists: %d"
              % tuple(len(gained[k]) for k in ("tc", "sl", "fw", "w", "as")))
        print("Players with new creeper coffins: %d | personal feasts: %d | chests: %d | golden chests: %d | blocks: %d"
              % tuple(len(gained[k]) for k in ("cc", "pf", "ch", "gc", "bp")))
    lap("lifetime lookups (active players)")
    # the order the badge emojis are shown in (after the star and the fire emoji)
    badges = [(KILLS_TIERS, gains), (SKY_LORD_TIERS, gained["sl"]), (FALLEN_TIERS, gained["fw"]),
              (ACE_TIERS, gained["tc"]), (WINS_TIERS, gained["w"]), (ASSISTS_TIERS, gained["as"]),
              (COFFIN_TIERS, gained["cc"]), (FEAST_TIERS, gained["pf"]), (CHEST_TIERS, gained["ch"]),
              (GOLDEN_TIERS, gained["gc"]), (BLOCKS_TIERS, gained["bp"])]
    stars = [star_for(ratios.get(n), {"red_star": "R"}) for n in active]
    print("Active players with a star: %d" % sum(1 for x in stars if x))

    # 7. Parties: which of the active players are in a party? (uses the same active list as above)
    parties = {}
    parties_ok = False
    party_ids = set()
    try:
        if active:
            parties, answered, visible = find_parties(active, ratio_deadline)
            print("Active players with party info: %d of %d | parties found: %d"
                  % (visible, len(active), len(parties)))
            parties_ok = answered > 0              # if nothing answered, keep the old message as it is
            # Party members (even ones who aren't active) get stars too, so look up the ones we don't know yet
            party_ids = {u for party in parties.values() for u, _name in party["members"] if clean_uuid(u)}
            need = [u for u in party_ids if needs_ratio(u)]
            if need:
                print("Looking up lifetime kills per game for party members:", len(need))
                got = run_batches(need, lifetime_query, parse_ratio, ratio_deadline, LIFETIME_BATCH_SIZE)
                for uuid, info in got.items():
                    ratios[uuid] = lifetime_entry(info, now)
        else:
            parties_ok = True                      # nobody active, so there are no active parties
    except Exception as error:
        print("Could not look up parties (carrying on without them):", str(error)[:150])

    lap("party lookups")
    # 8. Post the messages (Active Players, and Active Public Parties)
    def make_embed(emoji_map):
        return discord.Embed(
            description=build_description(active, names, ratios, emoji_map, fire, badges),
            color=0xFF8C00,
        )

    def make_party_embed(emoji_map):
        return discord.Embed(
            description=build_party_description(parties, ratios, emoji_map),
            color=0xFF8C00,
        )

    posts = [("players", make_embed)]
    if parties_ok:
        posts.append(("parties", make_party_embed))       # if the party lookup failed, the old parties message is left as it is
    if not post_to_discord(token, channel_id, posts):
        raise SystemExit(1)
    lap("posting to Discord")

    # 9. Only after a successful post, save the notes for next time
    new_kills = {}
    for uuid in uuids:
        if uuid in fresh:
            new_kills[uuid] = fresh[uuid]
        elif uuid in old_kills:
            new_kills[uuid] = old_kills[uuid]
    save_state({
        "kills": new_kills,
        "read": [u for u in uuids if u in fresh],          # who we could read this time (used to ignore players coming back from hidden stats)
        "ratios": {n: r for n, r in ratios.items() if n in names or n in party_ids},
        "updated": int(time.time()),
    })
    save_active_days(active_days)

    # 10. Add newly found players (with stats on) to the player list
    added = [u for u in board if u in stats_on and u not in players]
    for uuid in added:
        players[uuid] = names[uuid]
    if added:
        print("Added new players to players.json:", len(added))
    save_players(players)
    print("Done in %d seconds." % (time.time() - started))


if __name__ == "__main__":
    main()
