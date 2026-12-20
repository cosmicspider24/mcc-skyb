"""One-time setup for the Daily Highlights bot: saves everyone's lifetime stats as the starting base list.
Run it with the 'Save highlights base list' workflow. It can be run again any time; it only adds players that are missing."""
import time

import active
import highlights
from mcc_api.island import set_api_key

BUDGET_MINUTES = 40        # stops after this long and saves what it has; run it again to continue
CHUNK = highlights.BATCH_SIZE * 25     # progress is saved after about this many players


def main():
    api_key = active.setting("MCC_API_KEY")
    if not api_key:
        print("Missing MCC_API_KEY.")
        raise SystemExit(1)
    set_api_key(api_key)

    started = time.time()
    deadline = started + BUDGET_MINUTES * 60
    players = active.load_players()
    base = highlights.load_base()
    if not base["updated"]:
        # the day this scan counts as (named after the date it started); the bot starts posting after one full day
        base["updated"] = str(active.day_label(active.datetime.now(active.NY)))

    todo = [u for u in players if u not in base["players"]]
    print("Players on the list: %d | already saved: %d | still to save: %d"
          % (len(players), len(players) - len(todo), len(todo)))

    saved = 0
    for start in range(0, len(todo), CHUNK):
        if time.time() > deadline:
            print("Out of time, saving what I have. Run it again to continue.")
            break
        found = highlights.read_numbers(todo[start:start + CHUNK], deadline)
        for uuid, info in found.items():
            base["players"][uuid] = info["nums"]
        saved += len(found)
        highlights.save_base(base)                        # saved after every group, so nothing is lost
        print("Saved so far: %d of %d" % (saved, len(todo)))

    left = len([u for u in players if u not in base["players"]])
    print("Done in %d seconds. Players without saved stats: %d (hidden stats, or never played Quads)" % (time.time() - started, left))


if __name__ == "__main__":
    main()
