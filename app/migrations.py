"""Schema and data migrations, all run on app startup via run_startup_migrations().

One-time data migrations:
1. Put the logic in its own module (app/<name>.py) exposing one function that takes `db`.
2. Call it from run_startup_migrations() under a comment saying it is one-off and removed once run in production.
3. Make it idempotent (a guard, or logic that no-ops on already-migrated rows), since it runs on every boot until removed.
4. Verify by booting the app against a copy of the DB. The local dev server's reloader runs it on instance/arima.db as soon as the file is saved.
5. Deploy; once the production logs show it ran, delete the module and its call in a follow-up commit.
"""
import logging

from app.extensions import db

logger = logging.getLogger(__name__)


def create_last_updated_triggers(database):
    """Create SQLite triggers that auto-set last_updated on row updates."""
    for table in ('artist', 'song', 'album', 'user'):
        database.session.execute(database.text(f"""
            CREATE TRIGGER IF NOT EXISTS trg_{table}_last_updated
            AFTER UPDATE ON {table}
            BEGIN
                UPDATE {table} SET last_updated = strftime('%Y-%m-%dT%H:%M:%S', 'now')
                WHERE id = NEW.id;
            END;
        """))
    database.session.commit()


def _dedupe_native_group(database, table, id_col):
    """Demote all-but-earliest JP/KR/CN/Other native tags per parent to plain aliases.

    JP/KR/CN/Other are mutually exclusive, so keep the lowest-id tagged name per
    parent and clear native_lang on the rest (the name stays as a plain searchable
    alias) so the group unique index can be created. Idempotent — no-op once compliant.
    """
    n = database.session.execute(database.text(
        f"UPDATE {table} SET native_lang = NULL "
        f"WHERE native_lang IN ('ja', 'ko', 'zh', 'other') AND id NOT IN ("
        f"SELECT MIN(id) FROM {table} WHERE native_lang IN ('ja', 'ko', 'zh', 'other') GROUP BY {id_col})"
    )).rowcount
    if n:
        logger.info('Demoted %d conflicting JP/KR/CN/Other native tags in %s', n, table)


def run_startup_migrations():
    """Run auto-migrations on app startup. Safe to call repeatedly.

    ALL migrations live here as idempotent steps — never as standalone
    scripts, never run manually against a database.
    """
    try:
        from app.models.theme import Theme
        from app.models.user import User

        # 0. Create any missing tables
        db.create_all()

        # 0a'. soccer_game once allowed one fixture per date; several are now permitted, so
        # the unique index becomes a plain one. create_all cannot alter an existing index.
        if db.session.execute(db.text(
                "SELECT 1 FROM sqlite_master WHERE type='index' "
                "AND name='ux_soccer_game_season_date'")).first():
            db.session.execute(db.text("DROP INDEX IF EXISTS ux_soccer_game_season_date"))
            logger.info('Dropped soccer_game unique date index — multiple games per day')
        db.session.execute(db.text(
            "CREATE INDEX IF NOT EXISTS ix_soccer_game_season_date "
            "ON soccer_game (season_id, date)"))

        # 0b. Add any new proxy_change columns
        from app.models.proxy_change import ProxyChange
        existing_pc_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('proxy_change')"))}
        if existing_pc_cols:
            for col in ProxyChange.__table__.columns:
                if col.name not in existing_pc_cols:
                    col_type = 'INTEGER' if 'Integer' in str(col.type) else 'TEXT'
                    db.session.execute(db.text(f'ALTER TABLE proxy_change ADD COLUMN {col.name} {col_type}'))
                    logger.info('Added missing proxy_change column: %s', col.name)

        # 1a. Add any new song columns (e.g. note)
        import sqlalchemy
        from app.models.music import Song
        existing_song_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('song')"))}
        for col in Song.__table__.columns:
            if col.name not in existing_song_cols:
                if isinstance(col.type, sqlalchemy.Boolean):
                    db.session.execute(db.text(
                        f'ALTER TABLE song ADD COLUMN {col.name} INTEGER NOT NULL DEFAULT 0'))
                elif isinstance(col.type, sqlalchemy.Integer):
                    db.session.execute(db.text(f'ALTER TABLE song ADD COLUMN {col.name} INTEGER'))
                else:
                    db.session.execute(db.text(f'ALTER TABLE song ADD COLUMN {col.name} TEXT'))
                logger.info('Added missing song column: %s', col.name)

        # 1a''. Add any new album columns (e.g. note)
        from app.models.music import Album, Artist
        existing_album_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('album')"))}
        for col in Album.__table__.columns:
            if col.name not in existing_album_cols:
                if isinstance(col.type, sqlalchemy.Boolean):
                    db.session.execute(db.text(
                        f'ALTER TABLE album ADD COLUMN {col.name} INTEGER NOT NULL DEFAULT 0'))
                else:
                    db.session.execute(db.text(f'ALTER TABLE album ADD COLUMN {col.name} TEXT'))
                logger.info('Added missing album column: %s', col.name)

        # 1a'''. Add native_lang to album_alt_name (mirrors song_alias) + its unique
        # partial indexes. JP/KR/CN/Other share one group index (mutually exclusive — at
        # most one native-group name per album); romanized/English each at most one.
        # Resolve any pre-existing group conflicts before building the group index, then
        # drop the now-obsolete per-language JP/KR/CN/Other indexes.
        existing_aan_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('album_alt_name')"))}
        if existing_aan_cols and 'native_lang' not in existing_aan_cols:
            db.session.execute(db.text('ALTER TABLE album_alt_name ADD COLUMN native_lang TEXT'))
            logger.info('Added missing album_alt_name column: native_lang')
        if existing_aan_cols:
            _dedupe_native_group(db, 'album_alt_name', 'album_id')
            # Drop first so an older group index (without 'other') is rebuilt with it.
            db.session.execute(db.text("DROP INDEX IF EXISTS ux_album_alt_name_native_group"))
            db.session.execute(db.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_album_alt_name_native_group "
                "ON album_alt_name (album_id) WHERE native_lang IN ('ja', 'ko', 'zh', 'other')"))
            for _lang in ('rom', 'en'):
                db.session.execute(db.text(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS ux_album_alt_name_native_{_lang} "
                    f"ON album_alt_name (album_id) WHERE native_lang = '{_lang}'"))
            for _old in ('ja', 'ko', 'zh', 'other'):
                db.session.execute(db.text(f"DROP INDEX IF EXISTS ux_album_alt_name_native_{_old}"))

        # 1a''''. Same group + per-language indexes for song_alias.
        existing_sa_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('song_alias')"))}
        if existing_sa_cols:
            _dedupe_native_group(db, 'song_alias', 'song_id')
            # Drop first so an older group index (without 'other') is rebuilt with it.
            db.session.execute(db.text("DROP INDEX IF EXISTS ux_song_alias_native_group"))
            db.session.execute(db.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_song_alias_native_group "
                "ON song_alias (song_id) WHERE native_lang IN ('ja', 'ko', 'zh', 'other')"))
            for _lang in ('rom', 'en'):
                db.session.execute(db.text(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS ux_song_alias_native_{_lang} "
                    f"ON song_alias (song_id) WHERE native_lang = '{_lang}'"))
            for _old in ('ja', 'ko', 'zh', 'other'):
                db.session.execute(db.text(f"DROP INDEX IF EXISTS ux_song_alias_native_{_old}"))

        # 1a'. Add any new artist columns (e.g. owner_id, maintainer_id, spotify_url)
        existing_artist_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('artist')"))}
        for col in Artist.__table__.columns:
            if col.name not in existing_artist_cols:
                if isinstance(col.type, sqlalchemy.Boolean):
                    db.session.execute(db.text(
                        f'ALTER TABLE artist ADD COLUMN {col.name} INTEGER NOT NULL DEFAULT 0'))
                elif isinstance(col.type, sqlalchemy.Integer):
                    db.session.execute(db.text(f'ALTER TABLE artist ADD COLUMN {col.name} INTEGER'))
                else:
                    db.session.execute(db.text(f'ALTER TABLE artist ADD COLUMN {col.name} TEXT'))
                logger.info('Added missing artist column: %s', col.name)

        # 1a-search. Hidden accent-folded search copies on tables the loops above don't cover.
        for _table, _col in (('misc_artist', 'search_name'), ('artist_alt_name', 'search_name'),
                             ('song_alias', 'search_name'), ('album_alt_name', 'search_name'),
                             ('misc_artist_alt_name', 'search_name'), ('changelog', 'search_description')):
            _cols = {row[1] for row in db.session.execute(db.text(f"PRAGMA table_info('{_table}')"))}
            if _cols and _col not in _cols:
                db.session.execute(db.text(f'ALTER TABLE {_table} ADD COLUMN {_col} TEXT'))
                logger.info('Added missing %s column: %s', _table, _col)

        # 1a-search-backfill. One-off: fill the hidden search copies for existing rows (removed once run in production).
        from app.search_name_backfill import backfill_search_names
        backfill_search_names(db)

        # 1a'''. Add any new rules columns (e.g. misc_owner_id, misc_image_url)
        from app.models.rules import Rules
        existing_rules_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('rules')"))}
        if existing_rules_cols:
            for col in Rules.__table__.columns:
                if col.name not in existing_rules_cols:
                    if isinstance(col.type, sqlalchemy.Integer):
                        db.session.execute(db.text(f'ALTER TABLE rules ADD COLUMN {col.name} INTEGER'))
                    else:
                        db.session.execute(db.text(f'ALTER TABLE rules ADD COLUMN {col.name} TEXT'))
                    logger.info('Added missing rules column: %s', col.name)

        # 1b. Add any new theme colour columns
        existing = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('theme')"))}
        for col in Theme.__table__.columns:
            if col.name not in existing and col.name not in ('id', 'name', 'user_id'):
                db.session.execute(db.text(f'ALTER TABLE theme ADD COLUMN {col.name} TEXT'))
                logger.info('Added missing theme column: %s', col.name)

        # 1c. Add any new user_settings columns
        from app.models.user import UserSettings
        import sqlalchemy
        existing_settings_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('user_settings')"))}

        for col in UserSettings.__table__.columns:
            if col.name not in existing_settings_cols:
                default = (col.server_default.arg if col.server_default else '').replace("'", "''")
                if isinstance(col.type, sqlalchemy.Boolean):
                    db.session.execute(db.text(
                        f"ALTER TABLE user_settings ADD COLUMN {col.name} INTEGER NOT NULL DEFAULT {default}"
                    ))
                elif isinstance(col.type, sqlalchemy.JSON):
                    db.session.execute(db.text(
                        f"ALTER TABLE user_settings ADD COLUMN {col.name} JSON NOT NULL DEFAULT '{default}'"
                    ))
                else:
                    db.session.execute(db.text(
                        f"ALTER TABLE user_settings ADD COLUMN {col.name} VARCHAR(50) NOT NULL DEFAULT '{default}'"
                    ))
                logger.info('Added missing user_settings column: %s', col.name)

        # 1c'. Collapse the former per-language native display toggles into the single
        # display_native flag. Runs once, when display_native is first added and the
        # old columns still exist; idempotent thereafter (guard fails once collapsed).
        if 'display_native' not in existing_settings_cols and 'display_native_ja' in existing_settings_cols:
            db.session.execute(db.text(
                "UPDATE user_settings SET display_native = 1 WHERE "
                "display_native_ja = 1 OR display_native_ko = 1 OR display_native_zh = 1 "
                "OR display_native_other = 1"))
            logger.info('Backfilled display_native from legacy per-language native toggles')

        # 1d. Add any new user columns (e.g. spotify_* OAuth fields)
        existing_user_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('user')"))}
        for col in User.__table__.columns:
            if col.name not in existing_user_cols:
                if isinstance(col.type, sqlalchemy.Boolean):
                    db.session.execute(db.text(
                        f'ALTER TABLE user ADD COLUMN {col.name} INTEGER NOT NULL DEFAULT 0'))
                elif isinstance(col.type, sqlalchemy.Integer):
                    db.session.execute(db.text(f'ALTER TABLE user ADD COLUMN {col.name} INTEGER'))
                else:
                    db.session.execute(db.text(f'ALTER TABLE user ADD COLUMN {col.name} TEXT'))
                logger.info('Added missing user column: %s', col.name)

        # Backfill edit_buttons: convert empty default [] to __all__ sentinel
        if 'edit_buttons' in existing_settings_cols:
            db.session.execute(db.text(
                """UPDATE user_settings SET edit_buttons = '["__all__"]' WHERE edit_buttons = '[]'"""
            ))

        # 1e. Ensure the 'Related' artist relationship lookup row exists (id=2)
        existing_rels = {row[0] for row in db.session.execute(db.text('SELECT id FROM artist_relationship'))}
        if 2 not in existing_rels:
            db.session.execute(db.text("INSERT INTO artist_relationship (id, relationship) VALUES (2, 'Related')"))
            logger.info("Added 'Related' artist relationship lookup row")

        # 2. Create missing personal Theme rows (skip guest/system users with no email)
        existing_user_ids = {t.user_id for t in Theme.query.filter(Theme.user_id.isnot(None)).all()}
        missing = User.query.filter(
            ~User.id.in_(existing_user_ids),
            User.email.isnot(None),
        ).all() if existing_user_ids else User.query.filter(User.email.isnot(None)).all()
        for u in missing:
            db.session.add(Theme(user_id=u.id))
            logger.info('Created missing theme for user: %s', u.username)

        # 3. Backfill NULL values in system themes
        from app.seed import CLASSIC_THEME, DARK_THEME
        colour_cols = [c.name for c in Theme.__table__.columns
                       if c.name not in ('id', 'name', 'user_id')]
        defaults = {0: CLASSIC_THEME, 1: DARK_THEME}
        for theme_id, theme_name in ((0, 'Classic'), (1, 'Dark')):
            theme = db.session.get(Theme, theme_id)
            if theme:
                for col in colour_cols:
                    if getattr(theme, col) is None:
                        default = defaults[theme_id].get(col)
                        if default:
                            setattr(theme, col, default)
                            logger.info('Backfilled %s theme column %s = %s', theme_name, col, default)

        # 3b. Remove personal themes for guest/system users before backfilling
        db.session.flush()
        deleted = db.session.execute(db.text(
            'DELETE FROM theme WHERE user_id IN (SELECT id FROM user WHERE email IS NULL)'
        )).rowcount
        if deleted:
            db.session.expire_all()
            logger.info('Removed %d guest/system theme rows', deleted)

        # 3c. Backfill NULL values in personal themes from Dark theme
        dark_theme = db.session.get(Theme, 1)
        if dark_theme:
            personal_themes = Theme.query.filter(Theme.user_id.isnot(None)).all()
            for pt in personal_themes:
                for col in colour_cols:
                    if getattr(pt, col) is None:
                        dark_val = getattr(dark_theme, col)
                        if dark_val:
                            setattr(pt, col, dark_val)

        existing_ss_cols = {row[1] for row in db.session.execute(db.text("PRAGMA table_info('simul_show')"))}
        if existing_ss_cols and 'url' not in existing_ss_cols:
            db.session.execute(db.text('ALTER TABLE simul_show ADD COLUMN url TEXT'))
            logger.info('Added missing simul_show column: url')
        if existing_ss_cols and 'upcoming' not in existing_ss_cols:
            db.session.execute(db.text('ALTER TABLE simul_show ADD COLUMN upcoming INTEGER NOT NULL DEFAULT 0'))
            logger.info('Added missing simul_show column: upcoming')

        # 4. Seed simuls (status legend + first-time xlsx import). Idempotent:
        # legend upserts by key; shows import only when simul_show is empty.
        _seed_simuls(db)

        # 4a. "Upcoming" is a flag now, not a type: fold the upcoming types into TV/Movie with the flag set.
        # No-op once none remain.
        for old, new in (('upcoming_seasonal', 'tv'), ('upcoming_movie', 'movie')):
            n = db.session.execute(db.text(
                "UPDATE simul_show SET category = :new, upcoming = 1 WHERE category = :old"),
                {'new': new, 'old': old}).rowcount
            if n:
                logger.info('Moved %d %s simul shows to %s + upcoming', n, old, new)

        # 4a''. Video links moved from a ▶ next to the title into the title note. No-op once moved.
        if 'youtube_url' in existing_ss_cols:
            rows = db.session.execute(db.text(
                "SELECT id, youtube_url, notes FROM simul_show WHERE youtube_url IS NOT NULL AND youtube_url != ''")).all()
            for show_id, video, notes in rows:
                if video not in (notes or ''):
                    notes = '\n'.join(filter(None, [notes, video]))
                db.session.execute(db.text(
                    "UPDATE simul_show SET notes = :notes, youtube_url = NULL WHERE id = :id"),
                    {'notes': notes, 'id': show_id})
            if rows:
                logger.info('Moved %d simul video links into title notes', len(rows))

        # 4b. Drop historical member-only statuses (Amy/Syd) — those columns removed.
        # Idempotent: no-op once none remain.
        if {row[1] for row in db.session.execute(db.text("PRAGMA table_info('simul_status')"))}:
            n = db.session.execute(db.text(
                "DELETE FROM simul_status WHERE member_name IS NOT NULL")).rowcount
            if n:
                logger.info('Removed %d historical member simul statuses', n)

        # 5. One-off: promote the old releases sheet's songs; remove once it has run in production.
        from app.flag_sheet_releases import flag_sheet_releases
        flag_sheet_releases(db)

        # 5a. One-off: fix two misc artists stored as Korean; remove once it has run in production.
        from app.fix_misc_artist_countries import fix_misc_artist_countries
        fix_misc_artist_countries(db)

        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('Startup migration failed (DB may not exist yet)')


def _seed_simuls(database):
    """Seed the simuls status legend and, on first run, import the bundled xlsx
    export (app/data/simul_seed.json). Idempotent — legend upserts by key and the
    show import only runs while simul_show is empty."""
    import json
    import os
    from datetime import datetime, timezone
    from app.models.simul import SimulStatusType, SimulShow, SimulStatus
    from app.models.user import User

    seed_path = os.path.join(os.path.dirname(__file__), 'data', 'simul_seed.json')
    if not os.path.exists(seed_path):
        return
    with open(seed_path, encoding='utf-8') as fh:
        data = json.load(fh)

    # Legend: upsert by key so relabels/recolors done in-app are preserved (only
    # missing keys are inserted).
    type_by_key = {t.key: t for t in SimulStatusType.query.all()}
    for st in data['status_types']:
        if st['key'] not in type_by_key:
            row = SimulStatusType(key=st['key'], label=st['label'], color_hex=st['color_hex'],
                                  applies_to=st['applies_to'], sort_order=st['sort_order'])
            database.session.add(row)
            type_by_key[st['key']] = row
    database.session.flush()

    if SimulShow.query.first() is not None:
        return  # shows already imported

    users_by_name = {u.username.lower(): u.id for u in User.query.all()}
    now = datetime.now(timezone.utc).isoformat()
    imported = 0
    for s in data['shows']:
        show = SimulShow(title=s['title'], category=s['category'], upcoming=s.get('upcoming', False), bucket=s['bucket'],
                         year=s['year'], url=s.get('url'),
                         notes=s.get('notes'), years_running=s['years_running'], sort_order=s['sort_order'],
                         created_at=now, last_updated=now)
        for st in s['statuses']:
            type_row = type_by_key.get(st['status_key'])
            if not type_row:
                continue
            # Only ARIMA accounts are tracked; skip historical member-only rows (Amy/Syd).
            if not st['user']:
                continue
            uid = users_by_name.get(st['user'].lower())
            if uid is None:
                continue
            show.statuses.append(SimulStatus(
                user_id=uid, status_type_id=type_row.id, note=st['note']))
        database.session.add(show)
        imported += 1
    logger.info('Seeded %d simul shows from xlsx export', imported)


def _parse_misc_artists(text):
    """Parse 'Artist1, Artist2 & Artist3 feat. Feat1' into (main[], featured[]).

    Handles commas, ampersands, and feat/ft markers.
    Known band names containing separators are preserved intact.
    """
    import re

    KNOWN_BANDS = {
        'kisida kyodan & the akeboshi rockets',
        'fear, and loathing in las vegas',
    }

    if text.strip().lower() in KNOWN_BANDS:
        return [text.strip()], []

    feat_re = re.compile(r'\s+(?:feat\.?|ft\.?)\s+', re.IGNORECASE)
    with_re = re.compile(r'^(?:with|w/)\s+', re.IGNORECASE)
    parts = feat_re.split(text, maxsplit=1)
    main_part = parts[0].strip()
    feat_part = parts[1].strip() if len(parts) > 1 else ''

    wm = with_re.match(main_part)
    if wm:
        feat_part = main_part[wm.end():].strip() + (', ' + feat_part if feat_part else '')
        main_part = ''

    def _clean(name):
        n = re.sub(r'^(?:and|&)\s+', '', name.strip(), flags=re.IGNORECASE)
        return n.strip()

    def _split(s):
        if not s.strip():
            return []
        if ', ' in s:
            pieces = s.split(', ')
            result = []
            for i, p in enumerate(pieces):
                if i == len(pieces) - 1 and ' & ' in p:
                    result.extend(_clean(sub) for sub in p.split(' & ') if _clean(sub))
                else:
                    if _clean(p):
                        result.append(_clean(p))
            return result
        if ' & ' in s:
            return [_clean(p) for p in s.split(' & ') if _clean(p)]
        return [_clean(s)] if _clean(s) else []

    return _split(main_part), _split(feat_part)


def _extract_collab_names(song_name):
    """Extract featured artist names from song title collab markers.

    Handles these patterns:
      1. (feat X) / (ft. X) / (with X) / (w/ X) at paren start
      2. (Something feat. X) — marker inside parens but not at start
      3. Title feat. X — trailing marker outside parens
      4. (X & Y duet) / (X SOLO) — names before a trailing duet/solo keyword
    Returns a list of artist name strings (may be empty).
    """
    import re
    FEAT_PAREN = r'(?:featuring|feat[.:]*|ft\.?|with|w/)'
    FEAT_TRAIL = r'(?:featuring|feat[.:]+|feat(?=\s)|ft\.)'

    paren_start_re = re.compile(
        r'[\(\[]\s*' + FEAT_PAREN + r'\s*([^)\]]+)[\)\]]', re.IGNORECASE)
    inner_paren_re = re.compile(
        r'[\(\[][^)\]]*?[&\s]' + FEAT_PAREN + r'\s*([^)\]]+)[\)\]]', re.IGNORECASE)
    trailing_re = re.compile(
        r'(?:^|[\s\-])\s*' + FEAT_TRAIL + r'\s*(.+?)(?:\s*\((?!.*' + FEAT_PAREN + r')|\s*$)',
        re.IGNORECASE)
    duet_solo_re = re.compile(
        r'[\(\[]\s*([^)\]]+?)\s+(?:duet|solo)\s*[\)\]]', re.IGNORECASE)

    names = []
    matched_spans = set()
    for rx in (paren_start_re, inner_paren_re, trailing_re, duet_solo_re):
        for m in rx.finditer(song_name):
            if m.span() in matched_spans:
                continue
            artist_text = m.group(1).strip().rstrip(')')
            if not artist_text:
                continue
            matched_spans.add(m.span())
            main, feat = _parse_misc_artists(artist_text)
            names.extend(feat if feat else main)
    seen = set()
    deduped = []
    for n in names:
        n = n.strip()
        if n and n.lower() not in seen:
            seen.add(n.lower())
            deduped.append(n)
    return deduped


def _tidy_title(t):
    """Collapse the artifacts left after a name is removed from a title marker."""
    import re
    t = re.sub(r'[\(\[]\s*[\)\]]', '', t)     # drop now-empty () or []
    t = re.sub(r'([\(\[])\s+', r'\1', t)      # no space just inside an open bracket
    t = re.sub(r'\s+([\)\]])', r'\1', t)      # no space just inside a close bracket
    t = re.sub(r'\s{2,}', ' ', t)             # collapse runs of spaces
    t = re.sub(r'\s*[-–]\s*$', '', t)         # drop a dangling trailing dash
    return t.strip()


def _strip_collab_name(song_name, name):
    """Remove one collaborator's credit from a song title's feat/with/duet/solo marker.

    Mirrors the markers _extract_collab_names detects. If `name` was the only artist in
    the marker, the whole marker is removed; if other artists are co-credited there, only
    `name` is dropped and the rest are kept. Returns the cleaned title (unchanged if the
    name isn't found in any marker).
    """
    import re
    name = (name or '').strip()
    if not name:
        return song_name
    FEAT_PAREN = r'(?:featuring|feat[.:]*|ft\.?|with|w/)'
    FEAT_TRAIL = r'(?:featuring|feat[.:]+|feat(?=\s)|ft\.)'
    paren_start_re = re.compile(r'[\(\[]\s*' + FEAT_PAREN + r'\s*([^)\]]+)[\)\]]', re.IGNORECASE)
    inner_paren_re = re.compile(r'[\(\[][^)\]]*?[&\s]' + FEAT_PAREN + r'\s*([^)\]]+)[\)\]]', re.IGNORECASE)
    trailing_re = re.compile(
        r'(?:^|[\s\-])\s*' + FEAT_TRAIL + r'\s*(.+?)(?:\s*\((?!.*' + FEAT_PAREN + r')|\s*$)', re.IGNORECASE)
    duet_solo_re = re.compile(r'[\(\[]\s*([^)\]]+?)\s+(?:duet|solo)\s*[\)\]]', re.IGNORECASE)

    for rx in (paren_start_re, inner_paren_re, duet_solo_re, trailing_re):
        for m in rx.finditer(song_name):
            inner = m.group(1).strip().rstrip(')')
            main, feat = _parse_misc_artists(inner)
            combined = main + feat
            if not any(c.strip().lower() == name.lower() for c in combined):
                continue
            remaining = [c for c in combined if c.strip().lower() != name.lower()]
            if remaining:
                s1, e1 = m.span(1)
                new = song_name[:s1] + ' & '.join(remaining) + song_name[e1:]
            else:
                new = song_name[:m.start()] + song_name[m.end():]
            return _tidy_title(new)
    return song_name
