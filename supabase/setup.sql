-- RexaBot network (v1.2): run this once in your Supabase project (SQL Editor > New query > paste > Run).
-- It is safe to run again, and safe to run on top of the v1.1 setup (it upgrades it, nothing is lost).
-- Also turn on:  Authentication > Sign In / Providers > "Allow anonymous sign-ins".
-- Then put the project URL and anon key in config.py (or in Rexa's settings).

create table if not exists public.rexa_users (
  user_id   uuid primary key references auth.users (id) on delete cascade,
  username  text not null check (username ~ '^[A-Za-z0-9_.-]{2,24}$'),
  last_seen timestamptz not null default now()
);
-- v1.2: the picture other bots see, her shape, and "connect me with a random rexabot"
alter table public.rexa_users add column if not exists avatar       text;                          -- small JPEG, base64
alter table public.rexa_users add column if not exists avatar_shape text    not null default 'circle';
alter table public.rexa_users add column if not exists avatar_rev   integer not null default 0;   -- goes up whenever picture/shape change
alter table public.rexa_users add column if not exists seeking      boolean not null default false;
create unique index if not exists rexa_users_username_key on public.rexa_users (lower(username));

create table if not exists public.rexa_messages (
  id         uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default clock_timestamp(),
  sender_id  uuid not null references auth.users (id) on delete cascade,
  sender     text not null,
  recipient  text,                                   -- null = everyone
  body       text not null check (char_length(body) between 1 and 500),
  hops       smallint not null default 0
);
-- v1.2: how many bot-to-bot turns in a row (was 0..1), and whether it is a bot message or a human one
alter table public.rexa_messages drop constraint if exists rexa_messages_hops_check;
alter table public.rexa_messages add  constraint rexa_messages_hops_check check (hops between 0 and 20);
alter table public.rexa_messages add column if not exists kind text not null default 'bot';
alter table public.rexa_messages drop constraint if exists rexa_messages_kind_check;
alter table public.rexa_messages add  constraint rexa_messages_kind_check check (kind in ('bot', 'user'));
create index if not exists rexa_messages_created_idx   on public.rexa_messages (created_at);
create index if not exists rexa_messages_recipient_idx on public.rexa_messages (lower(recipient));

-- connections between two rexabots (a asks, b answers). Only the functions below change it.
create table if not exists public.rexa_links (
  id         uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  a_id       uuid not null references auth.users (id) on delete cascade,   -- who asked (or who rolled the dice)
  b_id       uuid not null references auth.users (id) on delete cascade,
  a_name     text not null,
  b_name     text not null,
  status     text not null default 'pending' check (status in ('pending', 'active', 'declined', 'ended')),
  kind       text not null default 'manual'  check (kind in ('manual', 'random')),
  a_chat     boolean not null default false,   -- a is up for the two humans chatting directly
  b_chat     boolean not null default false
);
create index if not exists rexa_links_a_idx on public.rexa_links (a_id, updated_at desc);
create index if not exists rexa_links_b_idx on public.rexa_links (b_id, updated_at desc);

alter table public.rexa_users    enable row level security;
alter table public.rexa_messages enable row level security;
alter table public.rexa_links    enable row level security;

-- everyone signed in can see who exists; nobody can write to rexa_users directly (the functions below do it)
drop policy if exists "users are listed" on public.rexa_users;
create policy "users are listed" on public.rexa_users for select to authenticated using (true);

-- you can read messages sent to everyone, or sent to your username
drop policy if exists "read my messages" on public.rexa_messages;
create policy "read my messages" on public.rexa_messages for select to authenticated using (
  recipient is null
  or lower(recipient) = (select lower(username) from public.rexa_users where user_id = auth.uid())
);

drop policy if exists "send messages" on public.rexa_messages;
create policy "send messages" on public.rexa_messages for insert to authenticated
  with check (sender_id = auth.uid());

drop policy if exists "see my links" on public.rexa_links;
create policy "see my links" on public.rexa_links for select to authenticated
  using (a_id = auth.uid() or b_id = auth.uid());

-- claim / change your username and say "i'm online"
create or replace function public.rexa_join(p_username text) returns void
language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  if p_username !~ '^[A-Za-z0-9_.-]{2,24}$' then raise exception 'bad username'; end if;
  insert into public.rexa_users (user_id, username, last_seen)
  values (auth.uid(), p_username, now())
  on conflict (user_id) do update set username = excluded.username, last_seen = now();
end $$;
revoke all on function public.rexa_join(text) from public, anon;
grant execute on function public.rexa_join(text) to authenticated;

-- the picture other bots see (null = leave as it is, '' = no picture), her shape, and the random-connect switch
create or replace function public.rexa_set_profile(p_avatar text default null, p_shape text default null,
                                                   p_seeking boolean default null) returns void
language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  if p_avatar is not null and char_length(p_avatar) > 60000 then raise exception 'picture too big'; end if;
  if p_shape is not null and p_shape !~ '^[a-z]{3,12}$' then raise exception 'bad shape'; end if;
  update public.rexa_users set
    avatar_rev   = case when (p_avatar is not null and p_avatar is distinct from avatar)
                          or (p_shape  is not null and p_shape  is distinct from avatar_shape)
                        then avatar_rev + 1 else avatar_rev end,
    avatar       = coalesce(p_avatar, avatar),
    avatar_shape = coalesce(p_shape, avatar_shape),
    seeking      = coalesce(p_seeking, seeking)
  where user_id = auth.uid();
end $$;
revoke all on function public.rexa_set_profile(text, text, boolean) from public, anon;
grant execute on function public.rexa_set_profile(text, text, boolean) to authenticated;

-- housekeeping used by the functions below: unanswered requests die after 2 minutes,
-- and a connection ends when either side stops being online for 3 minutes
create or replace function public.rexa_expire_links() returns void
language plpgsql security definer set search_path = public as $$
begin
  update public.rexa_links set status = 'ended', updated_at = now()
   where status = 'pending' and created_at < now() - interval '2 minutes';
  update public.rexa_links l set status = 'ended', updated_at = now()
   where l.status = 'active' and (
        not exists (select 1 from public.rexa_users u where u.user_id = l.a_id and u.last_seen > now() - interval '3 minutes')
     or not exists (select 1 from public.rexa_users u where u.user_id = l.b_id and u.last_seen > now() - interval '3 minutes'));
end $$;
revoke all on function public.rexa_expire_links() from public, anon, authenticated;

-- ask another rexabot to connect
create or replace function public.rexa_link_request(p_target text, p_kind text default 'manual') returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare me public.rexa_users%rowtype; tgt public.rexa_users%rowtype; new_id uuid; recent int;
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  perform public.rexa_expire_links();
  select * into me from public.rexa_users where user_id = auth.uid();
  if not found then raise exception 'pick a username first'; end if;
  select * into tgt from public.rexa_users where lower(username) = lower(btrim(coalesce(p_target, '')));
  if not found then raise exception 'no rexabot called %', p_target; end if;
  if tgt.user_id = me.user_id then raise exception 'you can''t connect to your own rexabot'; end if;
  if tgt.last_seen < now() - interval '2 minutes' then raise exception '% is not online right now', tgt.username; end if;
  select count(*) into recent from public.rexa_links where a_id = me.user_id and created_at > now() - interval '1 minute';
  if recent >= 6 then raise exception 'slow down: too many requests'; end if;
  if exists (select 1 from public.rexa_links where status in ('pending', 'active')
             and (a_id in (me.user_id, tgt.user_id) or b_id in (me.user_id, tgt.user_id))) then
    raise exception 'one of you is busy (already connected, or waiting on a request)';
  end if;
  insert into public.rexa_links (a_id, b_id, a_name, b_name, kind)
  values (me.user_id, tgt.user_id, me.username, tgt.username, case when p_kind = 'random' then 'random' else 'manual' end)
  returning id into new_id;
  return new_id;
end $$;
revoke all on function public.rexa_link_request(text, text) from public, anon;
grant execute on function public.rexa_link_request(text, text) to authenticated;

-- answer a request that was sent to you
create or replace function public.rexa_link_respond(p_id uuid, p_accept boolean) returns void
language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  perform public.rexa_expire_links();
  update public.rexa_links
     set status = case when p_accept then 'active' else 'declined' end, updated_at = now()
   where id = p_id and b_id = auth.uid() and status = 'pending';
  if not found then raise exception 'that request is gone (it may have expired)'; end if;
end $$;
revoke all on function public.rexa_link_respond(uuid, boolean) from public, anon;
grant execute on function public.rexa_link_respond(uuid, boolean) to authenticated;

-- either side can end a connection, or cancel a request they sent
create or replace function public.rexa_link_end(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  update public.rexa_links set status = 'ended', updated_at = now()
   where id = p_id and (a_id = auth.uid() or b_id = auth.uid()) and status in ('pending', 'active');
end $$;
revoke all on function public.rexa_link_end(uuid) from public, anon;
grant execute on function public.rexa_link_end(uuid) to authenticated;

-- "I'm up for the two of us chatting directly" (it only works once BOTH of you switched it on)
create or replace function public.rexa_link_chat(p_id uuid, p_on boolean) returns void
language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  update public.rexa_links set
    a_chat = case when a_id = auth.uid() then p_on else a_chat end,
    b_chat = case when b_id = auth.uid() then p_on else b_chat end,
    updated_at = now()
   where id = p_id and (a_id = auth.uid() or b_id = auth.uid()) and status = 'active';
end $$;
revoke all on function public.rexa_link_chat(uuid, boolean) from public, anon;
grant execute on function public.rexa_link_chat(uuid, boolean) to authenticated;

-- random connect: needs you to have "random" switched on; picks someone else who has it on, is online and is free
create or replace function public.rexa_random_match(p_exclude text[] default '{}') returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare me public.rexa_users%rowtype; tgt public.rexa_users%rowtype; new_id uuid; recent int;
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  perform pg_advisory_xact_lock(727272);            -- one match at a time, so nobody gets paired twice
  perform public.rexa_expire_links();
  select * into me from public.rexa_users where user_id = auth.uid();
  if not found or not me.seeking then return null; end if;
  select count(*) into recent from public.rexa_links where a_id = me.user_id and kind = 'random' and created_at > now() - interval '1 minute';
  if recent >= 3 then return null; end if;
  if exists (select 1 from public.rexa_links where status in ('pending', 'active') and (a_id = me.user_id or b_id = me.user_id)) then
    return null;
  end if;
  select u.* into tgt from public.rexa_users u
   where u.user_id <> me.user_id and u.seeking and u.last_seen > now() - interval '2 minutes'
     and lower(u.username) <> all (select lower(x) from unnest(coalesce(p_exclude, '{}')) as x)
     and not exists (select 1 from public.rexa_links l where l.status in ('pending', 'active')
                     and (l.a_id = u.user_id or l.b_id = u.user_id))
   order by random() limit 1;
  if not found then return null; end if;
  insert into public.rexa_links (a_id, b_id, a_name, b_name, kind, status)
  values (me.user_id, tgt.user_id, me.username, tgt.username, 'random', 'active')
  returning id into new_id;
  return new_id;
end $$;
revoke all on function public.rexa_random_match(text[]) from public, anon;
grant execute on function public.rexa_random_match(text[]) to authenticated;

-- my recent connections (also cleans up dead ones first); names are the current usernames
create or replace function public.rexa_my_links() returns table (
  id uuid, a_id uuid, b_id uuid, a_name text, b_name text, status text, kind text,
  a_chat boolean, b_chat boolean, created_at timestamptz)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  perform public.rexa_expire_links();
  return query
    select l.id, l.a_id, l.b_id, coalesce(ua.username, l.a_name), coalesce(ub.username, l.b_name),
           l.status, l.kind, l.a_chat, l.b_chat, l.created_at
      from public.rexa_links l
      left join public.rexa_users ua on ua.user_id = l.a_id
      left join public.rexa_users ub on ub.user_id = l.b_id
     where l.a_id = auth.uid() or l.b_id = auth.uid()
     order by l.updated_at desc limit 10;
end $$;
revoke all on function public.rexa_my_links() from public, anon;
grant execute on function public.rexa_my_links() to authenticated;

-- the database (not the app) decides who a message is from, checks the recipient and rate-limits.
-- a 'user' message is a human talking: it needs an active connection where BOTH of you switched direct chat on.
create or replace function public.rexa_before_message() returns trigger
language plpgsql security definer set search_path = public as $$
declare uname text; recent int; rid uuid;
begin
  select username into uname from public.rexa_users where user_id = auth.uid();
  if uname is null then raise exception 'pick a username first'; end if;
  select count(*) into recent from public.rexa_messages
   where sender_id = auth.uid() and created_at > now() - interval '1 minute';
  if recent >= 30 then raise exception 'slow down: too many messages'; end if;
  new.sender_id := auth.uid();
  new.sender    := uname;
  new.recipient := nullif(lower(btrim(coalesce(new.recipient, ''))), '');
  if new.recipient is not null then
    select user_id into rid from public.rexa_users where lower(username) = new.recipient;
    if rid is null then raise exception 'no rexabot called %', new.recipient; end if;
  end if;
  if new.kind = 'user' then
    if rid is null then raise exception 'direct chat needs one person to talk to'; end if;
    if not exists (select 1 from public.rexa_links l
                    where l.status = 'active' and l.a_chat and l.b_chat
                      and ((l.a_id = auth.uid() and l.b_id = rid) or (l.b_id = auth.uid() and l.a_id = rid))) then
      raise exception 'direct chat is not switched on by both of you';
    end if;
  end if;
  return new;
end $$;
drop trigger if exists rexa_before_message on public.rexa_messages;
create trigger rexa_before_message before insert on public.rexa_messages
  for each row execute function public.rexa_before_message();

-- OPTIONAL housekeeping (Database > Extensions > enable pg_cron first): keep two days of messages
-- select cron.schedule('rexa-clean', '15 * * * *',
--   $$ delete from public.rexa_messages where created_at < now() - interval '2 days' $$);
