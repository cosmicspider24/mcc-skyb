"""One-time setup: saves everyone's lifetime stats so new badges can be spotted from the very first game.
Run it with the 'Save starting stats' workflow. It can be run again any time; it skips players already saved."""
import time

import active
from mcc_api.island import set_api_key

BUDGET_MINUTES = 40        # stops after this long and saves what it has; run it again to continue


def main():
    api_key = active.setting("MCC_API_KEY")
    if not api_key:
        print("Missing MCC_API_KEY.")
        raise SystemExit(1)
    set_api_key(api_key)

    started = time.time()
    deadline = started + BUDGET_MINUTES * 60
    state = active.load_state()
    players = active.load_players()
    ratios = state["ratios"]

    todo = [uuid for uuid in players if "kdr" not in ratios.get(uuid, {})]
    print("Players on the list: %d | already saved: %d | still to save: %d"
          % (len(players), len(players) - len(todo), len(todo)))

    saved = 0
    chunk = active.LIFETIME_BATCH_SIZE * 20            # save progress every ~300 players
    for start in range(0, len(todo), chunk):
        if time.time() > deadline:
            print("Out of time, saving what I have. Run it again to continue.")
            break
        group = todo[start:start + chunk]
        got = active.run_batches(group, active.lifetime_query, active.parse_ratio,
                                 deadline, active.LIFETIME_BATCH_SIZE)
        now = time.time()
        for uuid, info in got.items():
            if "kdr" not in ratios.get(uuid, {}):       # never overwrite newer notes
                ratios[uuid] = active.lifetime_entry(info, now)
                saved += 1
        active.save_state(state)                       # saved after every group, so nothing is lost
        print("Saved so far: %d of %d" % (saved, len(todo)))

    left = len([u for u in players if "kdr" not in ratios.get(u, {})])
    print("Done in %d seconds. Players still without saved stats: %d" % (time.time() - started, left))
    if left:
        print("Run this again to finish the rest.")


if __name__ == "__main__":
    main()
