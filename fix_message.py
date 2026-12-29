"""One-time fix: edits ONE old highlights message so the streak lines say 'Sky Lords', 'Fallen Warriors'
and 'Team Crushers' with capitals. Nothing else in the message is changed.
Run it by hand from the Actions tab ("Fix message")."""
import asyncio
import os
import re

import discord

CHANNEL_ID = 1584236891228868769        # from the message link
MESSAGE_ID = 1587386168427806741        # from the message link

NAMES = ("Sky Lords", "Fallen Warriors", "Team Crushers")


def fix_text(text):
    """Only touches lines that are streak sentences ('... -day streak for ...'). Returns the new text."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if "-day streak for" not in line:
            continue
        for name in NAMES:
            line = re.sub(re.escape(name), name, line, flags=re.IGNORECASE)
        lines[i] = line
    return "\n".join(lines)


def main():
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        print("Missing DISCORD_TOKEN.")
        raise SystemExit(1)
    bot = discord.Client(intents=discord.Intents.default())
    result = {"ok": False}

    @bot.event
    async def on_ready():
        try:
            channel = bot.get_channel(CHANNEL_ID) or await bot.fetch_channel(CHANNEL_ID)
            message = await channel.fetch_message(MESSAGE_ID)
            if message.author.id != bot.user.id:
                print("This message was not posted by the bot, so I am leaving it alone.")
                return
            old = message.content
            new = fix_text(old)
            if new == old:
                print("Nothing to change. The streak lines already look right.")
                result["ok"] = True
                return
            await message.edit(content=new)
            print("Done. Edited the message. New streak lines:")
            for line in new.split("\n"):
                if "-day streak for" in line:
                    print("  " + line)
            result["ok"] = True
        except discord.Forbidden:
            print("Discord said no (missing permission to see or edit that message).")
        except discord.NotFound:
            print("Could not find that message or channel.")
        except Exception as error:
            print("Something went wrong:", error)
        finally:
            await bot.close()

    bot.run(token)
    if not result["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
