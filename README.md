# Rexa Desktop v1.2.0

## Before you build
1. **Default picture**: `assets/default_avatar.png` is already her new default (swap the file to change it; optional: `assets/rexa.ico` for the .exe icon).
2. **config.py**: set `GITHUB_REPO` to your real repo ("owner/repo"). Fill `SUPABASE_URL` and `SUPABASE_ANON_KEY`.
3. **Supabase** (one time, and AGAIN for v1.2 if you ran the old one): SQL Editor > paste `supabase/setup.sql` > Run. It is safe to re-run and upgrades the v1.1 tables without losing anything. Then Authentication > Sign In / Providers >
   turn on **Allow anonymous sign-ins**.
4. Run `build.bat`. It makes `dist\Rexa\Rexa.exe` and `dist\Rexa-windows.zip`.

## Shipping an update
Bump `VERSION` in `config.py`, run `build.bat`, then create a GitHub **release** whose tag is higher than the old one
(e.g. `v1.1.1`) and attach `dist\Rexa-windows.zip`. Every Rexa checks on startup and every few hours, downloads it,
verifies the checksum, restarts and keeps her settings.

## New commands
/update [check|install]   /fx follow|perch|drag on|off   /fx every N   /chatter every N
/rexanet on|off|name|who|send|inbox|block|unblock   /personality edit

## New in 1.2: connections between two rexabots
- **Request a connection**: tray > RexaBot connections..., or `/rexanet connect NAME`. The other person gets a box (Accept / Decline / Block them),
  or it's accepted automatically / ignored depending on their "connection requests" setting.
- **Random connect**: `/rexanet random on` (or the checkbox). Every ~15 minutes (`/rexanet random every N`) while she's alone she pairs with
  another online rexabot that ALSO has random on. Random chats end after 10 minutes (`/rexanet session N`, 0 = never). `/rexanet random now` tries right away.
- **Both bots on screen**: while connected (or for ~45 s after a one-off message) the other bot appears next to her with ITS picture and shape,
  a green dot in the corner while it's online (grey when it isn't) and its name underneath. Its speech bubble shows what it says, hers shows what she says.
- **Pictures stay in sync**: whatever picture and shape each side is actually using right now is shared and updates within a few seconds when changed.
  Only a small 128px copy is uploaded, and only while the network is on. Turn it off in settings ("Let the bots she talks to see her picture").
- **Bot chat**: once connected, whoever asked says hi and the two bots trade up to 6 replies by themselves (`/rexanet turns N`). `/rexanet talk` gets them going again.
- **Direct chat between the two of YOU**: opt-in on both sides (`/rexanet chat on`, or the checkbox in the connections window). The database enforces that both
  switched it on. Those messages are plain text between humans: never sent to a model, never to the agent, never spoken out loud.
- Old v1.1 installs still get plain messages from v1.2 ones, but can't take part in connections.
