import json
import re
from datetime import datetime, timezone

from flask import request, abort, jsonify, redirect, url_for
from flask_login import login_required, current_user

from sqlalchemy import func
from app.extensions import db
from app.models.music import Album, Song, Artist, ArtistSong, AlbumSong, Rating, album_genres, song_genres, SongMiscArtist, MiscArtist, SongAlias, AlbumAltName
from app.models.lookups import Genre, AlbumType
from app.services.audit import log_change
from app.services.events import publish
from app.services.search import text_match, alias_field, fold_accents
from app.services.dates import is_valid_release_date
from app.services.proxy_change import close_orphaned_proxy_changes
from app.decorators import role_required, EDITOR_OR_ADMIN

from app.routes.edit import edit_bp, _require_edit_mode, _get_filters, _verify_password, _parse_id_list
from app.routes.edit.song import parse_theme, single_song_album_ids, replace_genres, current_genre_ids, set_song_genres


@edit_bp.route('/album/<int:album_id>/name', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_name(album_id):
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    name = request.form.get('value', '').strip()
    if not name:
        abort(400)
    old_name = album.name
    if name == old_name:
        return name
    album.name = name
    log_change(current_user, f'Renamed "{old_name}" album to "{name}"', album=album)
    db.session.commit()
    return name


@edit_bp.route('/album/<int:album_id>/release-date', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_release_date(album_id):
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    value = request.form.get('value', '').strip()
    new_date = None if value == '' else value
    if new_date and not is_valid_release_date(new_date):
        abort(400)
    if new_date == album.release_date:
        return value
    album.release_date = new_date
    log_change(current_user, f'Changed release date of "{album.name}" album to {value or "none"}', album=album)
    db.session.commit()
    return value


@edit_bp.route('/album/<int:album_id>/spotify-url', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_spotify_url(album_id):
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    url = (request.form.get('value', '') or '').strip() or None
    if url and url.lower() == 'n/a':
        url = 'n/a'  # sentinel: album is not on Spotify
    elif url and not url.startswith('https://'):
        abort(400)
    old = album.spotify_url
    album.spotify_url = url
    if url == 'n/a' and old != 'n/a':
        log_change(current_user, f'Marked "{album.name}" album as not on Spotify', album=album, change_type='link')
        # Cascade: songs in this album with no Spotify link are also not on Spotify.
        cascaded = [s for s in album.songs if not (s.spotify_url or '').strip()]
        for song in cascaded:
            song.spotify_url = 'n/a'
        if cascaded:
            log_change(current_user,
                       f'Marked {len(cascaded)} unlinked song(s) in "{album.name}" album as not on Spotify',
                       album=album, change_type='link')
    elif url and url != 'n/a' and (not old or old == 'n/a'):
        log_change(current_user, f'Added Spotify link to "{album.name}" album', album=album, change_type='link')
    elif not url and old:
        log_change(current_user, f'Removed Spotify link from "{album.name}" album', album=album, change_type='link')
    elif url != old:
        log_change(current_user, f'Updated Spotify link on "{album.name}" album', album=album, change_type='link')
    db.session.commit()
    return url or ''


@edit_bp.route('/album/<int:album_id>/confirm-date', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_confirm_date(album_id):
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    album.date_confirmed = not album.date_confirmed
    log_change(current_user,
               f'{"Confirmed" if album.date_confirmed else "Unconfirmed"} release date of "{album.name}"',
               album=album)
    db.session.commit()
    return json.dumps({'date_confirmed': album.date_confirmed}), 200, \
        {'Content-Type': 'application/json'}


@edit_bp.route('/album/<int:album_id>/note', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_note(album_id):
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    note = (request.form.get('value', '') or '').strip() or None
    old_note = album.note
    album.note = note
    if note and not old_note:
        log_change(current_user, f'Added note to "{album.name}"', album=album)
    elif not note and old_note:
        log_change(current_user, f'Removed note from "{album.name}"', album=album)
    elif note != old_note:
        log_change(current_user, f'Updated note on "{album.name}"', album=album)
    db.session.commit()
    return note or ''


@edit_bp.route('/album/<int:album_id>/type', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_type(album_id):
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    type_id = request.form.get('album_type_id', type=int)
    if type_id is None:
        abort(400)
    album_type = db.session.get(AlbumType, type_id)
    if album_type is None:
        abort(400)
    if type_id == album.album_type_id:
        return jsonify(id=album_type.id, type=album_type.type)
    album.album_type_id = type_id
    album.last_updated = datetime.now(timezone.utc).isoformat()
    log_change(current_user, f'Changed type of "{album.name}" album to {album_type.type}', album=album)
    db.session.commit()
    return jsonify(id=album_type.id, type=album_type.type)


@edit_bp.route('/album/<int:album_id>/genres', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_genres_edit(album_id):
    """Set genres for an album. Expects genre_ids as comma-separated list."""
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    genre_ids = _parse_id_list(request.form.get('genre_ids', '').strip())
    genres = Genre.query.filter(Genre.id.in_(genre_ids)).all() if genre_ids else []
    if len(genres) != len(genre_ids):
        abort(400)
    names = [g.genre for g in genres]
    now = datetime.now(timezone.utc).isoformat()
    if genre_ids != current_genre_ids(album_genres, album_genres.c.album_id, album_id):
        replace_genres(album_genres, album_genres.c.album_id, album_id, genre_ids)
        album.last_updated = now
        log_change(current_user, f'Set genres of "{album.name}" album to {", ".join(names) or "none"}', album=album)
    # A single-song album's genres are the song's genres, so keep the two in step.
    if single_song_album_ids([album_id]):
        song = Song.query.join(AlbumSong, AlbumSong.song_id == Song.id).filter(AlbumSong.album_id == album_id).one()
        set_song_genres(song, genre_ids, names, now)
    db.session.commit()
    return json.dumps(names), 200, {'Content-Type': 'application/json'}


@edit_bp.route('/album/<int:album_id>/alt-names', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_alt_names(album_id):
    """Replace an album's alternate-name list.

    Alternate names exist mainly to make hard-to-search albums findable; they
    are matched alongside the main name in the Albums search section. Each may be
    tagged native_lang 'ja', 'ko', 'zh', 'rom', 'en', or 'other' to designate it the
    native Japanese/Korean/Chinese, romanized, English, or other name (at most one of
    each), which the viewer's profile toggles can swap in as the album's display name.
    Expects JSON: {"alt_names": [{"name", "native_lang"}, ...]}.

    For backward compatibility a plain `value=` form body (one name per line, no
    native tags) is still accepted.
    """
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)

    payload = request.get_json(silent=True)
    seen = set()
    alt_names = []
    used_langs = set()
    if payload is not None:
        items = payload.get('alt_names', [])
    else:
        items = [{'name': line} for line in
                 (request.form.get('value', '') or '').replace('\r\n', '\n').split('\n')]
    for item in items:
        name = (item.get('name') or '').strip()
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        lang = (item.get('native_lang') or '').strip().lower() or None
        if lang not in (None, 'ja', 'ko', 'zh', 'rom', 'en', 'other'):
            abort(400)
        if lang is not None:
            # JP/KR/CN/Other are mutually exclusive, so they collapse to one group key.
            group = 'jkc' if lang in ('ja', 'ko', 'zh', 'other') else lang
            if group in used_langs:
                abort(400)
            used_langs.add(group)
        alt_names.append((name, lang))

    def _out():
        return jsonify(alt_names=[{'name': n, 'native_lang': l} for n, l in alt_names])
    current = sorted((a.name, a.native_lang) for a in album.alt_names)
    if current == sorted(alt_names):
        return _out()
    album.alt_names = [AlbumAltName(name=n, native_lang=l) for n, l in alt_names]
    album.last_updated = datetime.now(timezone.utc).isoformat()
    log_change(current_user, f'Updated alternate names for "{album.name}" album', album=album)
    db.session.commit()
    return _out()


@edit_bp.route('/album/<int:album_id>/move-artist', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_move_artist(album_id):
    """Reassign all songs in an album from one artist to another."""
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    source_id = request.form.get('source_artist_id', type=int)
    target_id = request.form.get('target_artist_id', type=int)
    if not source_id or not target_id or source_id == target_id:
        abort(400)
    source = db.session.get(Artist, source_id)
    target = db.session.get(Artist, target_id)
    if not source or not target:
        abort(400)

    song_ids = [row.song_id for row in AlbumSong.query.filter_by(album_id=album_id).all()]
    moved = 0
    for sid in song_ids:
        link = db.session.get(ArtistSong, (source_id, sid))
        if not link:
            continue
        was_main = link.artist_is_main
        # Remove source artist
        db.session.delete(link)
        # Add target artist with same role (skip if already linked)
        existing = db.session.get(ArtistSong, (target_id, sid))
        if not existing:
            db.session.add(ArtistSong(artist_id=target_id, song_id=sid, artist_is_main=was_main))
            moved += 1

    # If the album was directly attributed to the source, move that link too —
    # otherwise it keeps showing under the source after its songs have left.
    if album.artist_id == source_id:
        album.artist_id = target_id

    log_change(current_user,
               f'Moved {moved} songs in "{album.name}" from "{source.name}" to "{target.name}"',
               album=album)
    db.session.commit()
    return json.dumps({'ok': True, 'moved': moved}), 200, {'Content-Type': 'application/json'}


@edit_bp.route('/artist/<int:artist_id>/add-album', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def add_album_to_artist(artist_id):
    """Add a new album with songs to an existing artist."""
    _require_edit_mode()
    artist = db.session.get(Artist, artist_id)
    if artist is None:
        abort(404)

    try:
        data = json.loads(request.form.get('data', '{}'))
    except json.JSONDecodeError:
        abort(400)

    album_name_val = data.get('name', '').strip()
    release_date = data.get('release_date', '').strip()
    album_type_id = data.get('album_type_id')
    genre_ids = data.get('genre_ids', [])
    songs = data.get('songs', [])

    if not album_name_val or album_type_id is None:
        abort(400)
    if release_date and not is_valid_release_date(release_date):
        abort(400)
    if not genre_ids:
        abort(400)
    if not songs:
        abort(400)

    album = Album(
        name=album_name_val,
        release_date=release_date or None,
        album_type_id=int(album_type_id),
        submitted_by_id=current_user.id,
        artist_id=artist_id,
        spotify_url=(data.get('spotify_url') or None),
        note=(data.get('note') or '').strip() or None,
    )
    db.session.add(album)
    db.session.flush()

    for gid in genre_ids:
        db.session.execute(album_genres.insert().values(album_id=album.id, genre_id=int(gid)))

    new_song_count = 0
    for track_num, song_data in enumerate(songs, 1):
        existing_song_id = song_data.get('existing_song_id')
        if existing_song_id:
            # Link an existing song to this album
            existing_song = db.session.get(Song, existing_song_id)
            if existing_song is None:
                abort(400)
            already = AlbumSong.query.filter_by(song_id=existing_song_id, album_id=album.id).first()
            if not already:
                db.session.add(AlbumSong(album_id=album.id, song_id=existing_song_id, track_number=track_num))
            # Ensure the current artist is linked to this song so the album appears in their discography
            artist_link = ArtistSong.query.filter_by(artist_id=artist_id, song_id=existing_song_id).first()
            if not artist_link:
                db.session.add(ArtistSong(artist_id=artist_id, song_id=existing_song_id, artist_is_main=False))
        else:
            # Create a new song
            song_name = (song_data.get('name') or '').strip()
            if not song_name:
                abort(400)
            new_song_count += 1
            theme_type, theme_number = parse_theme(song_data.get('theme_type'), song_data.get('theme_number'))
            song = Song(
                name=song_name,
                submitted_by_id=current_user.id,
                theme_type=theme_type,
                theme_number=theme_number,
                is_lead=bool(song_data.get('is_lead')),
                is_promoted=bool(song_data.get('is_promoted') or song_data.get('is_lead')),
                is_remix=song_data.get('is_remix', False),
                is_cover=song_data.get('is_cover', False),
                spotify_url=song_data.get('spotify_url') or None,
                youtube_url=song_data.get('youtube_url') or None,
                note=(song_data.get('note') or '').strip() or None,
            )
            db.session.add(song)
            db.session.flush()

            db.session.add(AlbumSong(album_id=album.id, song_id=song.id, track_number=track_num))

            song_artists = song_data.get('artists')
            if song_artists:
                seen = set()
                for sa in song_artists:
                    sa_id = sa.get('artist_id') or artist_id
                    if sa_id in seen:
                        continue
                    seen.add(sa_id)
                    db.session.add(ArtistSong(artist_id=sa_id, song_id=song.id, artist_is_main=sa.get('is_main', True)))
            else:
                db.session.add(ArtistSong(artist_id=artist_id, song_id=song.id, artist_is_main=song_data.get('artist_is_main', True)))

            for ma in song_data.get('misc_artists') or []:
                mid = int(ma['misc_artist_id'])
                if db.session.get(MiscArtist, mid):
                    db.session.add(SongMiscArtist(song_id=song.id, misc_artist_id=mid, artist_is_main=bool(ma.get('is_main'))))

    existing_count = len(songs) - new_song_count
    if existing_count:
        log_change(current_user, f'Added "{album_name_val}" album with {new_song_count} new and {existing_count} existing songs', artist=artist, album=album)
    else:
        log_change(current_user, f'Added "{album_name_val}" album with {len(songs)} songs', artist=artist, album=album)

    db.session.commit()

    return json.dumps({'ok': True, 'album_id': album.id}), 200, {'Content-Type': 'application/json'}


@edit_bp.route('/album/<int:album_id>/search-songs')
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_search_songs(album_id):
    """Search songs not already in this album. Returns JSON list."""
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    q = request.args.get('q', '').strip()
    if len(q) < 2:
        return json.dumps([]), 200, {'Content-Type': 'application/json'}

    # Songs already in this album
    existing_ids = {r.song_id for r in AlbumSong.query.filter_by(album_id=album_id).all()}

    country_ids, genre_ids = _get_filters()
    query = db.session.query(Song, Album, Artist).join(
        AlbumSong, Song.id == AlbumSong.song_id
    ).join(
        Album, AlbumSong.album_id == Album.id
    ).join(
        ArtistSong, Song.id == ArtistSong.song_id
    ).join(
        Artist, ArtistSong.artist_id == Artist.id
    ).filter(
        text_match(q, Song.name, alias_field(Song.id, SongAlias.song_id, SongAlias.name)),
        ArtistSong.artist_is_main == True,
    )
    if country_ids:
        query = query.filter(Artist.country_id.in_(country_ids))
    if genre_ids:
        query = query.join(album_genres, Album.id == album_genres.c.album_id).filter(album_genres.c.genre_id.in_(genre_ids))
    rows = query.distinct().all()

    results = [{'id': s.id, 'name': s.name, 'artist': a.name, 'album': al.name}
               for s, al, a in rows if s.id not in existing_ids]
    return json.dumps(results), 200, {'Content-Type': 'application/json'}


@edit_bp.route('/album/<int:album_id>/add-song', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_add_song(album_id):
    """Add an existing song to this album."""
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    song_id = request.form.get('song_id', type=int)
    if song_id is None:
        abort(400)
    song = db.session.get(Song, song_id)
    if song is None:
        abort(400)

    existing = AlbumSong.query.filter_by(song_id=song_id, album_id=album_id).first()
    if existing:
        return json.dumps({'error': 'Song is already in this album'}), 400, {'Content-Type': 'application/json'}

    next_track = db.session.execute(db.text(
        'SELECT COALESCE(MAX(track_number), 0) + 1 FROM album_song WHERE album_id = :aid'
    ), {'aid': album_id}).scalar()

    db.session.add(AlbumSong(album_id=album_id, song_id=song_id, track_number=next_track))

    # Ensure the viewing artist is linked to this song so it appears in their discography
    artist_id = request.form.get('artist_id', type=int)
    if artist_id is not None:
        if db.session.get(Artist, artist_id) is None:
            abort(400)
        artist_link = ArtistSong.query.filter_by(artist_id=artist_id, song_id=song_id).first()
        if not artist_link:
            db.session.add(ArtistSong(artist_id=artist_id, song_id=song_id, artist_is_main=False))

    log_change(current_user,
               f'Added "{song.name}" to "{album.name}" album',
               song=song, album=album)
    db.session.commit()

    return json.dumps({'ok': True}), 200, {'Content-Type': 'application/json'}


@edit_bp.route('/album/<int:album_id>/create-song', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_create_song(album_id):
    """Create a brand-new song and add it to this album.

    Accepts JSON body: {name, artists: [{artist_id, is_main}], is_promoted, is_remix}
    """
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)

    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    artists = data.get('artists') or []
    if not name or not artists:
        abort(400)

    # Validate at least one main artist
    has_main = any(a.get('is_main') for a in artists)
    if not has_main:
        return json.dumps({'error': 'At least one main artist is required'}), 400, {'Content-Type': 'application/json'}

    song = Song(
        name=name,
        submitted_by_id=current_user.id,
        is_promoted=bool(data.get('is_promoted')),
        is_remix=bool(data.get('is_remix')),
        is_cover=bool(data.get('is_cover')),
        spotify_url=data.get('spotify_url') or None,
        youtube_url=data.get('youtube_url') or None,
        note=(data.get('note') or '').strip() or None,
    )
    db.session.add(song)
    db.session.flush()

    next_track = db.session.execute(db.text(
        'SELECT COALESCE(MAX(track_number), 0) + 1 FROM album_song WHERE album_id = :aid'
    ), {'aid': album_id}).scalar()

    db.session.add(AlbumSong(album_id=album_id, song_id=song.id, track_number=next_track))

    seen = set()
    for a in artists:
        try:
            aid = int(a['artist_id'])
        except (KeyError, TypeError, ValueError):
            abort(400)
        if aid in seen:
            continue
        seen.add(aid)
        if db.session.get(Artist, aid) is None:
            abort(400)
        db.session.add(ArtistSong(artist_id=aid, song_id=song.id, artist_is_main=bool(a.get('is_main'))))

    for ma in data.get('misc_artists') or []:
        mid = int(ma['misc_artist_id'])
        if db.session.get(MiscArtist, mid):
            db.session.add(SongMiscArtist(song_id=song.id, misc_artist_id=mid, artist_is_main=bool(ma.get('is_main'))))

    try:
        genre_ids = sorted({int(g) for g in (data.get('genre_ids') or [])})
    except (TypeError, ValueError):
        abort(400)
    if genre_ids:
        valid_ids = {g.id for g in Genre.query.filter(Genre.id.in_(genre_ids)).all()}
        for gid in genre_ids:
            if gid in valid_ids:
                db.session.execute(song_genres.insert().values(song_id=song.id, genre_id=gid))

    log_change(current_user,
               f'Created "{name}" song in "{album.name}" album',
               song=song, album=album)
    db.session.commit()

    return json.dumps({'ok': True, 'song_id': song.id}), 200, {'Content-Type': 'application/json'}


def _spotify_track_id(url):
    m = re.search(r'/track/([A-Za-z0-9]+)', url or '')
    return m.group(1) if m else None


def _import_name_key(name):
    # Exact-ish match only: stripping parentheticals would collapse "Song" and "Song (Inst.)"
    return ' '.join(fold_accents((name or '').lower()).split())


def _classify_spotify_tracks(album_id, tracks):
    """Tag each track: 'in_album' (skip), 'existing' (link that song), or 'new' (create)."""
    in_album = db.session.query(Song).join(AlbumSong, Song.id == AlbumSong.song_id).filter(AlbumSong.album_id == album_id).all()
    by_id = {tid: s for s in in_album for tid in [_spotify_track_id(s.spotify_url)] if tid}
    by_name = {_import_name_key(s.name): s for s in in_album}
    seen = set()
    out = []
    for t in tracks:
        name = (t.get('name') or '').strip()
        url = (t.get('spotify_url') or '').strip()
        tid = _spotify_track_id(url)
        key = tid or _import_name_key(name)
        row = {'name': name, 'spotify_url': url}
        match = (by_id.get(tid) if tid else None) or by_name.get(_import_name_key(name))
        if not name or key in seen or match:
            row['status'] = 'in_album'
            if match:
                row['song_name'] = match.name
        else:
            existing = Song.query.filter(Song.spotify_url.like(f'%/track/{tid}%')).first() if tid else None
            if existing:
                row.update(status='existing', song_id=existing.id, song_name=existing.name)
            else:
                row['status'] = 'new'
        seen.add(key)
        out.append(row)
    return out


@edit_bp.route('/album/<int:album_id>/spotify-import-preview')
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_spotify_import_preview(album_id):
    _require_edit_mode()
    if db.session.get(Album, album_id) is None:
        abort(404)
    url = request.args.get('url', '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    from app.services.spotify import fetch_album, SpotifyError
    try:
        data = fetch_album(url)
    except SpotifyError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify({'name': data['name'], 'tracks': _classify_spotify_tracks(album_id, data['tracks'])})


@edit_bp.route('/album/<int:album_id>/spotify-import', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def album_spotify_import(album_id):
    """Append previewed Spotify tracks to this album, skipping songs it already has."""
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    data = request.get_json(silent=True) or {}
    artist_id = data.get('artist_id') or album.artist_id
    if not artist_id or db.session.get(Artist, int(artist_id)) is None:
        abort(400)
    artist_id = int(artist_id)

    rows = _classify_spotify_tracks(album_id, data.get('tracks') or [])
    next_track = db.session.execute(db.text(
        'SELECT COALESCE(MAX(track_number), 0) + 1 FROM album_song WHERE album_id = :aid'
    ), {'aid': album_id}).scalar()
    created = linked = 0
    for row in rows:
        if row['status'] == 'in_album':
            continue
        if row['status'] == 'existing':
            song_id = row['song_id']
            if not ArtistSong.query.filter_by(artist_id=artist_id, song_id=song_id).first():
                db.session.add(ArtistSong(artist_id=artist_id, song_id=song_id, artist_is_main=False))
            linked += 1
        else:
            song = Song(name=row['name'], submitted_by_id=current_user.id, spotify_url=row['spotify_url'] or None)
            db.session.add(song)
            db.session.flush()
            song_id = song.id
            db.session.add(ArtistSong(artist_id=artist_id, song_id=song_id, artist_is_main=True))
            created += 1
        db.session.add(AlbumSong(album_id=album_id, song_id=song_id, track_number=next_track))
        next_track += 1

    skipped = len(rows) - created - linked
    if created or linked:
        log_change(current_user,
                   f'Imported {created} new and {linked} existing songs from Spotify into "{album.name}" album',
                   album=album)
        db.session.commit()
    return jsonify({'ok': True, 'created': created, 'linked': linked, 'skipped': skipped})


@edit_bp.route('/album/<int:album_id>/move-song', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def move_song(album_id):
    """Move a song relative to another song within an album (for drag-and-drop)."""
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    song_id = request.form.get('song_id', type=int)
    target_song_id = request.form.get('target_song_id', type=int)
    direction = request.form.get('direction', 'before')
    if not song_id or not target_song_id or song_id == target_song_id:
        abort(400)

    links = AlbumSong.query.filter_by(album_id=album_id).order_by(AlbumSong.track_number).all()
    old_idx = next((i for i, l in enumerate(links) if l.song_id == song_id), None)
    target_idx = next((i for i, l in enumerate(links) if l.song_id == target_song_id), None)
    if old_idx is None or target_idx is None:
        abort(404)

    moved = links.pop(old_idx)
    target_idx = next(i for i, l in enumerate(links) if l.song_id == target_song_id)
    new_idx = target_idx + 1 if direction == 'after' else target_idx
    links.insert(new_idx, moved)

    for i, link in enumerate(links):
        db.session.execute(db.text(
            'UPDATE album_song SET track_number = :tn WHERE album_id = :aid AND song_id = :sid'
        ), {'aid': album_id, 'sid': link.song_id, 'tn': -(i + 1)})
    for i, link in enumerate(links):
        db.session.execute(db.text(
            'UPDATE album_song SET track_number = :tn WHERE album_id = :aid AND song_id = :sid'
        ), {'aid': album_id, 'sid': link.song_id, 'tn': i + 1})
    db.session.commit()

    return json.dumps({'ok': True}), 200, {'Content-Type': 'application/json'}


@edit_bp.route('/album/<int:album_id>/delete-info')
@login_required
@role_required(EDITOR_OR_ADMIN)
def delete_album_info(album_id):
    """Return counts of songs and ratings that would be deleted with this album."""
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)
    album_songs = AlbumSong.query.filter_by(album_id=album_id).all()
    song_ids = [r.song_id for r in album_songs]
    songs_to_delete = 0
    ratings_to_delete = 0
    deleted_song_ids = []
    for sid in song_ids:
        other_albums = AlbumSong.query.filter(
            AlbumSong.song_id == sid, AlbumSong.album_id != album_id
        ).count()
        if other_albums == 0:
            songs_to_delete += 1
            ratings_to_delete += Rating.query.filter_by(song_id=sid).count()
            deleted_song_ids.append(sid)
    # Of the songs being permanently deleted, count those also credited to artists
    # other than this album's home artist — deleting the album removes them too.
    # "Other" covers both real artists (ArtistSong) and featured/misc artists
    # (SongMiscArtist), since most featured credits in this app are misc artists.
    home_id = album.artist_id
    if home_id is None and deleted_song_ids:
        main_link = ArtistSong.query.filter(
            ArtistSong.song_id.in_(deleted_song_ids), ArtistSong.artist_is_main == True).first()
        if main_link:
            home_id = main_link.artist_id
    other_artist_songs = 0
    other_real_ids = set()
    other_misc_ids = set()
    for sid in deleted_song_ids:
        real_ids = [l.artist_id for l in ArtistSong.query.filter_by(song_id=sid).all()
                    if l.artist_id != home_id]
        misc_ids = [l.misc_artist_id for l in SongMiscArtist.query.filter_by(song_id=sid).all()]
        if real_ids or misc_ids:
            other_artist_songs += 1
            other_real_ids.update(real_ids)
            other_misc_ids.update(misc_ids)
    names = []
    if other_real_ids:
        names += [a.name for a in Artist.query.filter(Artist.id.in_(other_real_ids)).all()]
    if other_misc_ids:
        names += [m.name for m in MiscArtist.query.filter(MiscArtist.id.in_(other_misc_ids)).all()]
    other_artists = sorted(names)
    return jsonify(songs=len(song_ids), songs_deleted=songs_to_delete,
                   ratings_deleted=ratings_to_delete,
                   other_artist_songs=other_artist_songs, other_artists=other_artists)


@edit_bp.route('/album/<int:album_id>/delete', methods=['POST'])
@login_required
@role_required(EDITOR_OR_ADMIN)
def delete_album(album_id):
    """Delete an album, its songs (unless shared), genres, and ratings."""
    _require_edit_mode()
    album = db.session.get(Album, album_id)
    if album is None:
        abort(404)

    # Get all songs in this album
    song_ids = [r.song_id for r in AlbumSong.query.filter_by(album_id=album_id).all()]

    # Skip password for empty orphaned albums (no songs, no artist)
    is_orphan = not song_ids and album.artist_id is None
    if not is_orphan and not _verify_password():
        return 'Incorrect password', 403

    # Capture artist ID before deletions so we can redirect back
    fallback_artist_id = None
    if song_ids:
        artist_link = ArtistSong.query.filter(ArtistSong.song_id.in_(song_ids)).first()
        if artist_link:
            fallback_artist_id = artist_link.artist_id

    for sid in song_ids:
        AlbumSong.query.filter_by(album_id=album_id, song_id=sid).delete()
        # Only delete song if it's not in any other album
        other_albums = AlbumSong.query.filter_by(song_id=sid).count()
        if other_albums > 0:
            continue
        ArtistSong.query.filter_by(song_id=sid).delete()
        Rating.query.filter_by(song_id=sid).delete()
        db.session.query(Song).filter_by(id=sid).delete()
        close_orphaned_proxy_changes(sid, current_user)

    album_name_val = album.name
    album_artist_id = album.artist_id
    # Resolve artist name: try album.artist_id first, fall back to song's main artist
    artist_name_val = None
    if album.artist:
        artist_name_val = album.artist.name
    elif song_ids:
        main_link = ArtistSong.query.filter(ArtistSong.song_id.in_(song_ids), ArtistSong.artist_is_main == True).first()
        if main_link:
            artist_obj = db.session.get(Artist, main_link.artist_id)
            if artist_obj:
                artist_name_val = artist_obj.name
    db.session.execute(album_genres.delete().where(album_genres.c.album_id == album_id))
    db.session.query(Album).filter_by(id=album_id).delete()
    context = f' ({artist_name_val})' if artist_name_val else ''
    log_change(current_user, f'Deleted "{album_name_val}" album{context} ({len(song_ids)} songs)', change_type='album')
    db.session.commit()
    _evt_artist_id = album_artist_id or fallback_artist_id
    if _evt_artist_id:
        publish('album-update', {'artist_id': _evt_artist_id})

    if fallback_artist_id:
        return redirect(url_for('artists.artist_detail', artist_id=fallback_artist_id))
    return redirect(request.referrer or url_for('home.home'))


@edit_bp.route('/spotify-album')
@login_required
@role_required(EDITOR_OR_ADMIN)
def spotify_album():
    """Fetch album metadata from a Spotify URL for pre-filling the add-album form."""
    _require_edit_mode()
    url = request.args.get('url', '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    from app.services.spotify import fetch_album, SpotifyError
    try:
        data = fetch_album(url)
    except SpotifyError as e:
        return jsonify({'error': str(e)}), 400
    data['artists'] = [
        {'id': a.id, 'name': a.name}
        for a in Artist.query.order_by(func.lower(Artist.name)).all()
    ]
    return jsonify(data)


@edit_bp.route('/spotify-playlist')
@login_required
@role_required(EDITOR_OR_ADMIN)
def spotify_playlist():
    """Fetch playlist metadata from a Spotify URL for pre-filling the add-album form."""
    _require_edit_mode()
    url = request.args.get('url', '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    from app.services.spotify import fetch_playlist, SpotifyError
    try:
        data = fetch_playlist(url)
    except SpotifyError as e:
        return jsonify({'error': str(e)}), 400
    data['artists'] = [
        {'id': a.id, 'name': a.name}
        for a in Artist.query.order_by(func.lower(Artist.name)).all()
    ]
    return jsonify(data)
