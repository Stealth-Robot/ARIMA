"""One-off: correct misc artists wrongly stored as Korean (Anitta is Brazilian, G.E.M. is from Hong Kong)."""
import logging

logger = logging.getLogger(__name__)

KOREAN, LATIN, CHINESE = 0, 4, 6
FIXES = ((1497, 'Anitta', LATIN), (3224, 'G.E.M.', CHINESE))


def fix_misc_artist_countries(db):
    for misc_id, name, country_id in FIXES:
        n = db.session.execute(db.text(
            "UPDATE misc_artist SET country_id = :c WHERE id = :id AND name = :name AND country_id = :korean"),
            {'c': country_id, 'id': misc_id, 'name': name, 'korean': KOREAN}).rowcount
        if n:
            logger.info('Set misc artist %s country to %d', name, country_id)
