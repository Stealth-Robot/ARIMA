import os

from flask import Blueprint, request, session, render_template, redirect, url_for, Response, jsonify, send_file, current_app
from flask_login import login_required, current_user

from app.extensions import db
from app.services import avatar_cache
from app.models.theme import Theme
from app.models.user import User, UserSettings, StatsPageUser

profile_bp = Blueprint('profile', __name__)


@profile_bp.route('/profile')
@login_required
def profile():
    """Profile page — user settings."""
    themes = Theme.query.order_by(Theme.id).all()
    # Build display names for themes
    theme_list = []
    for t in themes:
        if t.name:
            display = t.name
        elif t.owner:
            display = f"{t.owner.username}'s Theme"
        else:
            display = f'Theme #{t.id}'
        theme_list.append({'id': t.id, 'name': display})

    # Current settings
    from app.models.user import DEFAULT_RATING_LABELS
    if current_user.is_system_or_guest:
        settings = {
            'theme': session.get('theme', 1),
            'include_featured': session.get('include_featured', False),
            'include_remixes': session.get('include_remixes', False),
            'show_rated_remixes': session.get('show_rated_remixes', True),
            'include_covers': session.get('include_covers', True),
            'album_sort_order': session.get('album_sort_order', 'desc'),
            'song_button_size': session.get('song_button_size', 13),
            'rating_labels': DEFAULT_RATING_LABELS,
            'show_my_key': False,
            'show_default_key': True,
            'hide_autogen_youtube': session.get('hide_autogen_youtube', False),
            'hide_all_youtube': session.get('hide_all_youtube', False),
            'hide_all_spotify': session.get('hide_all_spotify', False),
            'spotify_open_in_app': session.get('spotify_open_in_app', True),
            'show_track_numbers': session.get('show_track_numbers', True),
            'show_full_album_date': session.get('show_full_album_date', True),
            'hide_osts': session.get('hide_osts', False),
            'hide_misc_featured': session.get('hide_misc_featured', False),
            'search_show_hidden': session.get('search_show_hidden', False),
            'search_ignore_punctuation': session.get('search_ignore_punctuation', False),
            'hide_misc_on_artist': session.get('misc_scope_filter') == 'misc-only',
            'display_native': session.get('display_native', False),
            'display_romanized': session.get('display_romanized', False),
            'display_english': session.get('display_english', False),
            **{'display_%s_scope_%s' % (p, l): session.get('display_%s_scope_%s' % (p, l), False)
               for p in ('en', 'rom', 'nat') for l in ('ja', 'ko', 'zh', 'other')},
        }
    else:
        s = current_user.settings
        settings = {
            'theme': s.theme if s else 0,
            'include_featured': s.include_featured if s else False,
            'include_remixes': s.include_remixes if s else False,
            'show_rated_remixes': getattr(s, 'show_rated_remixes', True) if s else True,
            'include_covers': s.include_covers if s else True,
            'album_sort_order': s.album_sort_order if s else 'desc',
            'song_button_size': s.song_button_size if s else 13,
            'rating_labels': {score: s.rating_label(score) for score in range(6)} if s else DEFAULT_RATING_LABELS,
            'show_my_key': s.show_my_key_bool if s else False,
            'show_default_key': s.show_default_key_bool if s else True,
            'hide_autogen_youtube': getattr(s, 'hide_autogen_youtube', False) if s else False,
            'hide_all_youtube': getattr(s, 'hide_all_youtube', False) if s else False,
            'hide_all_spotify': getattr(s, 'hide_all_spotify', False) if s else False,
            'spotify_open_in_app': getattr(s, 'spotify_open_in_app', True) if s else True,
            'show_track_numbers': getattr(s, 'show_track_numbers', True) if s else True,
            'show_full_album_date': getattr(s, 'show_full_album_date', True) if s else True,
            'hide_osts': getattr(s, 'hide_osts', False) if s else False,
            'hide_misc_featured': getattr(s, 'hide_misc_featured', False) if s else False,
            'search_show_hidden': getattr(s, 'search_show_hidden', False) if s else False,
            'search_ignore_punctuation': getattr(s, 'search_ignore_punctuation', False) if s else False,
            'hide_misc_on_artist': (getattr(s, 'misc_scope_filter', 'all') == 'misc-only') if s else False,
            'display_native': getattr(s, 'display_native', False) if s else False,
            'display_romanized': getattr(s, 'display_romanized', False) if s else False,
            'display_english': getattr(s, 'display_english', False) if s else False,
            **{'display_%s_scope_%s' % (p, l): (getattr(s, 'display_%s_scope_%s' % (p, l), False) if s else False)
               for p in ('en', 'rom', 'nat') for l in ('ja', 'ko', 'zh', 'other')},
            'edit_buttons': s.visible_edit_buttons if s else set(UserSettings.EDIT_BUTTON_DEFAULTS),
        }

    # Stats page users — build ordered list with visibility flags
    stats_users = _get_stats_page_users()

    stats_mobile_only = True
    if not current_user.is_system_or_guest and current_user.settings:
        stats_mobile_only = getattr(current_user.settings, 'stats_users_mobile_only', True)

    return render_template('profile.html', themes=theme_list, settings=settings,
                           stats_users=stats_users, stats_mobile_only=stats_mobile_only)


def _apply_theme_settings(set_field, form):
    """Apply include_featured, include_remixes, and album_sort_order via set_field(key, value).

    When the profile form is submitted it always includes the 'theme' field, so
    checkbox absence means unchecked (False).  When the request comes from the
    navbar or artist page only explicitly present fields are updated.
    """
    from_profile_page = 'theme' in form
    if from_profile_page:
        set_field('include_featured', form.get('include_featured') == 'on')
        set_field('include_remixes', form.get('include_remixes') == 'on')
        set_field('show_rated_remixes', form.get('show_rated_remixes') == 'on')
        set_field('include_covers', form.get('include_covers') == 'on')
        set_field('show_track_numbers', form.get('show_track_numbers') == 'on')
        set_field('show_full_album_date', form.get('show_full_album_date') == 'on')
        set_field('hide_osts', form.get('hide_osts') == 'on')
        set_field('hide_misc_featured', form.get('hide_misc_featured') == 'on')
        set_field('search_show_hidden', form.get('search_show_hidden') == 'on')
        set_field('search_ignore_punctuation', form.get('search_ignore_punctuation') == 'on')
        set_field('display_native', form.get('display_native') == 'on')
        set_field('display_romanized', form.get('display_romanized') == 'on')
        set_field('display_english', form.get('display_english') == 'on')
        for _pfx in ('en', 'rom', 'nat'):
            for _lang in ('ja', 'ko', 'zh', 'other'):
                _k = 'display_%s_scope_%s' % (_pfx, _lang)
                set_field(_k, form.get(_k) == 'on')
        val = form.get('album_sort_order')
        set_field('album_sort_order', val if val in ('asc', 'desc') else 'desc')
        sbs = form.get('song_button_size', type=int)
        if sbs is not None:
            set_field('song_button_size', max(6, min(30, sbs)))
    else:
        if 'include_featured' in form:
            set_field('include_featured', form.get('include_featured') == 'on')
        if 'include_remixes' in form:
            set_field('include_remixes', form.get('include_remixes') == 'on')
        if 'include_covers' in form:
            set_field('include_covers', form.get('include_covers') == 'on')
        if 'album_sort_order' in form:
            val = form.get('album_sort_order')
            set_field('album_sort_order', val if val in ('asc', 'desc') else 'desc')


def _parse_misc_sort(form):
    """Validate misc sort field/direction from a form, returning (field, direction)."""
    field = form.get('misc_sort_field')
    direction = form.get('misc_sort_dir')
    if field not in ('name', 'release', 'artist', 'added'):
        field = 'added'
    if direction not in ('asc', 'desc'):
        direction = 'asc'
    return field, direction


def _valid_choice(val, valid, default):
    return val if val in valid else default


def _profile_misc_scope(current, form):
    """Map the profile's hide-misc-on-artist checkbox onto the misc page's 'Show' filter."""
    if form.get('hide_misc_on_artist') == 'on':
        return 'misc-only'
    # Unchecking only clears 'misc-only' so an 'On artist pages' choice made on the misc page survives.
    return 'all' if current == 'misc-only' else (current or 'all')


@profile_bp.route('/profile/settings', methods=['POST'])
@login_required
def update_settings():
    """Update user settings (filters, toggles, theme). Used by navbar, profile page, and remix toggle."""
    def _parse_ids(key):
        return [int(v) for v in request.form.getlist(key) if v and v.strip()]

    def _parse_year_range():
        years = _parse_ids('year_range')
        return sorted(years) if len(years) == 2 else []

    if current_user.is_system_or_guest:
        # Guest: store in session only
        if 'country_ids' in request.form:
            session['country_ids'] = _parse_ids('country_ids')
        if 'genre_ids' in request.form:
            session['genre_ids'] = _parse_ids('genre_ids')
        if 'year_range' in request.form:
            session['year_range'] = _parse_year_range()
        if 'theme' in request.form:
            val = request.form.get('theme')
            session['theme'] = int(val) if val else 0
            from app.cache import clear_theme_cache_for_user
            clear_theme_cache_for_user(current_user.id)
        _apply_theme_settings(lambda k, v: session.__setitem__(k, v), request.form)
        if 'link_visibility' in request.form:
            session['hide_autogen_youtube'] = request.form.get('hide_autogen_youtube') == 'on'
            session['hide_all_youtube'] = request.form.get('hide_all_youtube') == 'on'
            session['hide_all_spotify'] = request.form.get('hide_all_spotify') == 'on'
            session['spotify_open_in_app'] = request.form.get('spotify_open_in_app') == 'on'
        if 'misc_sort_field' in request.form:
            field, direction = _parse_misc_sort(request.form)
            session['misc_sort_field'] = field
            session['misc_sort_dir'] = direction
        if 'rated_filter' in request.form:
            session['rated_filter'] = _valid_choice(request.form.get('rated_filter'), ('all', 'unrated', 'rated'), 'all')
        if 'misc_scope_filter' in request.form:
            session['misc_scope_filter'] = _valid_choice(request.form.get('misc_scope_filter'), ('all', 'misc-only', 'on-artist'), 'all')
        if 'theme' in request.form:
            session['misc_scope_filter'] = _profile_misc_scope(session.get('misc_scope_filter'), request.form)
    else:
        settings = current_user.settings
        if not settings:
            settings = UserSettings(user_id=current_user.id)
            db.session.add(settings)
            current_user.settings = settings
        if settings:
            if 'country_ids' in request.form:
                settings.country_ids = _parse_ids('country_ids')
            if 'genre_ids' in request.form:
                settings.genre_ids = _parse_ids('genre_ids')
            if 'year_range' in request.form:
                settings.year_range = _parse_year_range()
            if 'theme' in request.form:
                val = request.form.get('theme')
                settings.theme = int(val) if val else 0
                from app.cache import clear_theme_cache_for_user
                clear_theme_cache_for_user(current_user.id)
            _apply_theme_settings(lambda k, v: setattr(settings, k, v), request.form)
            if 'link_visibility' in request.form:
                settings.hide_autogen_youtube = request.form.get('hide_autogen_youtube') == 'on'
                settings.hide_all_youtube = request.form.get('hide_all_youtube') == 'on'
                settings.hide_all_spotify = request.form.get('hide_all_spotify') == 'on'
                settings.spotify_open_in_app = request.form.get('spotify_open_in_app') == 'on'
            # Rating key labels + show_my_key (only from profile page form)
            if 'theme' in request.form:
                settings.show_my_key = request.form.get('show_my_key') == 'on'
                settings.show_default_key = request.form.get('show_default_key') == 'on'
                for score in range(6):
                    val = request.form.get(f'rating_label_{score}', '').strip()
                    if val:
                        setattr(settings, f'rating_label_{score}', val[:50])
            if 'edit_buttons_form' in request.form:
                vals = request.form.getlist('edit_buttons')
                if set(vals) == set(UserSettings.EDIT_BUTTON_DEFAULTS):
                    vals = ['__all__']
                settings.edit_buttons = vals
            if 'misc_sort_field' in request.form:
                settings.misc_sort_field, settings.misc_sort_dir = _parse_misc_sort(request.form)
            if 'rated_filter' in request.form:
                settings.rated_filter = _valid_choice(request.form.get('rated_filter'), ('all', 'unrated', 'rated'), 'all')
            if 'misc_scope_filter' in request.form:
                settings.misc_scope_filter = _valid_choice(request.form.get('misc_scope_filter'), ('all', 'misc-only', 'on-artist'), 'all')
            if 'theme' in request.form:
                settings.misc_scope_filter = _profile_misc_scope(settings.misc_scope_filter, request.form)
            db.session.commit()

    # If from profile page, redirect back; if HTMX, empty 200
    if request.headers.get('HX-Request'):
        return '', 200
    return redirect(url_for('profile.profile'))


@profile_bp.app_template_global('avatar_url')
def avatar_url(user):
    """Same-origin URL for a user's profile image; `v` changes with the image so it can be cached forever."""
    if not user:
        return url_for('static', filename='img/default_image.png')
    v = avatar_cache.url_key(user.profile_image)[:12] if user.profile_image else 'default'
    return url_for('profile.avatar', user_id=user.id, v=v)


@profile_bp.route('/avatar/<int:user_id>')
def avatar(user_id):
    user = db.session.get(User, user_id)
    path = avatar_cache.cached_path(user.profile_image) if user and user.profile_image else None
    if path:
        resp = send_file(path, max_age=31536000)
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        return resp
    resp = send_file(os.path.join(current_app.static_folder, 'img', 'default_image.png'),
                     max_age=31536000)
    # A broken image link gets retried soon instead of being pinned to the default.
    if user and user.profile_image:
        resp.headers['Cache-Control'] = 'public, max-age=300'
    else:
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    return resp


@profile_bp.route('/profile/image', methods=['POST'])
@login_required
def update_image():
    """Update profile image URL."""
    if current_user.is_system_or_guest:
        return redirect(url_for('profile.profile'))

    image_url = request.form.get('profile_image', '').strip()
    current_user.profile_image = image_url or None
    db.session.commit()
    return redirect(url_for('profile.profile'))


def _spotify_redirect_uri():
    """The OAuth redirect URI — must exactly match one registered in the
    Spotify dashboard. Prefer an explicit env override; else derive it."""
    import os
    return (os.environ.get('SPOTIFY_REDIRECT_URI')
            or url_for('profile.spotify_callback', _external=True))


@profile_bp.route('/profile/spotify/connect')
@login_required
def spotify_connect():
    """Kick off the Spotify Authorization Code flow.

    The profile page calls this via fetch (X-Requested-With), so an ineligible
    user gets the guidance as JSON and shows a toast in place — no full-page
    reload that would scroll back to the top. Direct (non-fetch) hits still get
    plain redirects.
    """
    import secrets
    from app.services import spotify_oauth
    wants_json = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    # Only users provisioned with a dedicated OAuth app can complete the flow;
    # everyone else would hit Spotify's redirect_uri/allowlist error page, so
    # guide them to request access instead of sending them there.
    if current_user.is_system_or_guest or not spotify_oauth.has_dedicated_oauth_app(current_user):
        msg = (
            "Per Spotify's policy you must be manually added to the allowlist. "
            "If you want to use the Spotify playlist creation and management "
            "features please reach out to Stealth with your full name and "
            "email associated with your Spotify account.")
        if wants_json:
            return jsonify({'error': msg})
        session['spotify_error'] = msg
        return redirect(url_for('profile.profile'))
    state = secrets.token_urlsafe(24)
    session['spotify_oauth_state'] = state
    url = spotify_oauth.authorize_url(_spotify_redirect_uri(), state, current_user)
    if wants_json:
        return jsonify({'authorize_url': url})
    return redirect(url)


@profile_bp.route('/spotify/callback')
@login_required
def spotify_callback():
    """Handle the redirect back from Spotify, exchange code, store tokens."""
    from app.services import spotify_oauth
    expected_state = session.pop('spotify_oauth_state', None)
    error = request.args.get('error')
    if error:
        session['spotify_error'] = f'Spotify authorization was cancelled ({error}).'
        return redirect(url_for('profile.profile'))
    state = request.args.get('state')
    code = request.args.get('code')
    if not code or not state or state != expected_state:
        session['spotify_error'] = 'Spotify authorization failed (invalid state).'
        return redirect(url_for('profile.profile'))
    try:
        token_data = spotify_oauth.exchange_code(
            code, _spotify_redirect_uri(), current_user)
        profile = spotify_oauth.fetch_me(token_data['access_token'])
        spotify_oauth.store_connection(current_user, token_data, profile)
        session['spotify_success'] = (
            f"Connected to Spotify as {profile['display_name']}.")
    except spotify_oauth.SpotifyOAuthError as e:
        session['spotify_error'] = f'Could not connect to Spotify: {e}'
    return redirect(url_for('profile.profile'))


@profile_bp.route('/profile/spotify/disconnect', methods=['POST'])
@login_required
def spotify_disconnect():
    """Unlink the user's Spotify account."""
    from app.services import spotify_oauth
    if current_user.is_system_or_guest:
        return redirect(url_for('profile.profile'))
    spotify_oauth.disconnect(current_user)
    session['spotify_success'] = 'Disconnected from Spotify.'
    return redirect(url_for('profile.profile'))


@profile_bp.route('/profile/toggle-rating-mode', methods=['POST'])
@login_required
def toggle_rating_mode():
    """Toggle rating mode between 'self' and 'all' for editors and admins."""
    if not current_user.is_editor_or_admin:
        return '', 403
    current = session.get('rating_mode', 'self')
    session['rating_mode'] = 'all' if current == 'self' else 'self'
    return redirect(request.referrer or url_for('home.home'))


def _get_stats_page_users():
    """Return ordered list of dicts with user info + visibility for the stats page users section."""
    if current_user.is_system_or_guest:
        return []

    # All ratable users (have sort_order = displayed on stats pages)
    all_users = User.query.filter(User.sort_order.isnot(None)).order_by(User.sort_order).all()
    prefs = {p.target_user_id: p for p in
             StatsPageUser.query.filter_by(owner_id=current_user.id).all()}

    if not prefs:
        # No preferences saved yet — show all users in default order, all visible
        return [{'user': u, 'visible': True, 'sort_order': i} for i, u in enumerate(all_users)]

    # Build list: users with prefs in their saved order, then any new users not yet in prefs
    result = []
    seen_ids = set()
    # First pass: users that have a pref entry, ordered by pref sort_order
    ordered_prefs = sorted(prefs.values(), key=lambda p: p.sort_order)
    for p in ordered_prefs:
        u = next((u for u in all_users if u.id == p.target_user_id), None)
        if u:
            result.append({'user': u, 'visible': p.visible, 'sort_order': p.sort_order})
            seen_ids.add(u.id)
    # Second pass: any users not yet in prefs (new users added after prefs were saved)
    max_order = max((p.sort_order for p in ordered_prefs), default=-1)
    for u in all_users:
        if u.id not in seen_ids:
            max_order += 1
            result.append({'user': u, 'visible': True, 'sort_order': max_order})
    return result


@profile_bp.route('/profile/stats-users/toggle', methods=['POST'])
@login_required
def toggle_stats_user():
    """Toggle visibility of a user on the stats page."""
    if current_user.is_system_or_guest:
        return '', 403

    target_id = request.form.get('target_user_id', type=int)
    if not target_id:
        return '', 400

    _ensure_stats_prefs()
    pref = StatsPageUser.query.filter_by(
        owner_id=current_user.id, target_user_id=target_id
    ).first()
    if pref:
        # Don't allow unchecking if it's the last visible user
        if pref.visible:
            visible_count = StatsPageUser.query.filter_by(
                owner_id=current_user.id, visible=True
            ).count()
            if visible_count <= 1:
                return '', 400
        pref.visible = not pref.visible
        db.session.commit()
    return '', 200


@profile_bp.route('/profile/stats-users/move-up', methods=['POST'])
@login_required
def stats_user_move_up():
    """Move a user up in the stats page order."""
    return _stats_user_move(request.form.get('target_user_id', type=int), 'up')


@profile_bp.route('/profile/stats-users/move-down', methods=['POST'])
@login_required
def stats_user_move_down():
    """Move a user down in the stats page order."""
    return _stats_user_move(request.form.get('target_user_id', type=int), 'down')


@profile_bp.route('/profile/stats-users/reset', methods=['POST'])
@login_required
def reset_stats_users():
    """Reset stats page user preferences to defaults."""
    if current_user.is_system_or_guest:
        return '', 403
    StatsPageUser.query.filter_by(owner_id=current_user.id).delete()
    db.session.commit()
    return '', 200


@profile_bp.route('/profile/stats-users/mobile-only', methods=['POST'])
@login_required
def toggle_stats_mobile_only():
    """Toggle whether stats page user prefs apply only on mobile."""
    if current_user.is_system_or_guest:
        return '', 403
    settings = current_user.settings
    if not settings:
        settings = UserSettings(user_id=current_user.id)
        db.session.add(settings)
        current_user.settings = settings
    settings.stats_users_mobile_only = not settings.stats_users_mobile_only
    db.session.commit()
    return '', 200


def _ensure_stats_prefs():
    """Ensure the current user has StatsPageUser rows for all ratable users."""
    existing = {p.target_user_id for p in
                StatsPageUser.query.filter_by(owner_id=current_user.id).all()}
    all_users = User.query.filter(User.sort_order.isnot(None)).order_by(User.sort_order).all()
    if len(existing) == len(all_users) and all(u.id in existing for u in all_users):
        return
    max_order = db.session.query(db.func.max(StatsPageUser.sort_order)).filter_by(
        owner_id=current_user.id
    ).scalar()
    max_order = max_order if max_order is not None else -1
    for u in all_users:
        if u.id not in existing:
            max_order += 1
            db.session.add(StatsPageUser(
                owner_id=current_user.id, target_user_id=u.id,
                visible=True, sort_order=max_order
            ))
    db.session.commit()


def _stats_user_move(target_id, direction):
    """Swap sort_order between a stats page user and their neighbour."""
    if current_user.is_system_or_guest or not target_id:
        return '', 400

    _ensure_stats_prefs()
    prefs = StatsPageUser.query.filter_by(
        owner_id=current_user.id
    ).order_by(StatsPageUser.sort_order).all()

    idx = next((i for i, p in enumerate(prefs) if p.target_user_id == target_id), None)
    if idx is None:
        return '', 400

    if direction == 'up' and idx > 0:
        neighbour = prefs[idx - 1]
    elif direction == 'down' and idx < len(prefs) - 1:
        neighbour = prefs[idx + 1]
    else:
        return '', 200

    target = prefs[idx]
    orig_target = target.sort_order
    orig_neighbour = neighbour.sort_order
    target.sort_order = -1
    db.session.flush()
    neighbour.sort_order = orig_target
    db.session.flush()
    target.sort_order = orig_neighbour
    db.session.commit()
    return '', 200


@profile_bp.route('/profile/reset-password', methods=['POST'])
@login_required
def reset_password():
    """Reset the current user's password."""
    if current_user.is_system_or_guest:
        return '', 403
    new_password = request.form.get('new_password', '').strip()
    confirm_password = request.form.get('confirm_password', '').strip()
    if not new_password or not confirm_password:
        session['pw_error'] = 'Both fields are required.'
        return redirect(url_for('profile.profile'))
    if new_password != confirm_password:
        session['pw_error'] = 'Passwords do not match.'
        return redirect(url_for('profile.profile'))
    if len(new_password) < 4:
        session['pw_error'] = 'Password must be at least 4 characters.'
        return redirect(url_for('profile.profile'))
    from app.routes.auth import _hash_password
    current_user.password = _hash_password(new_password)
    db.session.commit()
    session['pw_success'] = 'Password updated.'
    return redirect(url_for('profile.profile'))
