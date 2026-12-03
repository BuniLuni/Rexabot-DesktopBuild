"""Things you edit once: her version, where she updates from, and which Supabase project her network uses."""

VERSION = "1.5.5"   # bump this AND the GitHub release tag (v1.5.5 ...) every time you publish an update

# "owner/repo" of her GitHub page. Her auto-updater looks at the newest *release* of this repo.
GITHUB_REPO = "BuniLuni/Rexa-Desktop"   # <- change to your real repo

# Supabase project for the RexaBot network (run supabase/setup.sql in it first).
# The anon / publishable key is meant to be public, so it's fine to ship it inside the app.
SUPABASE_URL = ""        # e.g. https://abcdxyz.supabase.co
SUPABASE_ANON_KEY = ""   # Project Settings > API > anon / publishable key
