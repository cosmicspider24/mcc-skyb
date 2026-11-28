# Sky Battle Quads Discord leaderboard

This version is prepared for GitHub Actions. It runs once every 10 minutes,
updates the existing leaderboard post, and exits. Your laptop does not need
to stay on.

## Important security note

Do NOT upload `config.txt`. Add the three credentials as GitHub Actions
repository secrets named `DISCORD_TOKEN`, `MCC_API_KEY`, and `CHANNEL_ID`.

The repository must be public for GitHub-hosted scheduled runs to be free.
The Python source will therefore be visible to everyone, but the secrets
will not be included in the repository.

## Discord bot permissions

The bot needs permission to:
- View the target channel
- Read Message History
- Send Messages
- Embed Links

## GitHub Actions

The workflow is in `.github/workflows/update-bot.yml`. It runs every 10
minutes (America/New_York time) and can also be started manually from the
Actions tab.

The bot searches the last 100 channel messages for its previous leaderboard
embed so it can edit the same post even though each GitHub runner is temporary.
