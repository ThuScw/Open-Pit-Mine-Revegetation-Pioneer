"""Availability of an exact satellite product version, separate from its sensing time."""

import datetime as dt
import re


BEIJING = dt.timezone(dt.timedelta(hours=8))
SAFE_GENERATION = re.compile(r'S2[A-D]_MSIL2A_\d{8}T\d{6}_N\d{4}_R\d{3}_T\d{2}[A-Z]{3}_(\d{8}T\d{6})(?:\.SAFE)?')


def _timestamp(value):
    if not isinstance(value, str) or 'T' not in value:
        return None
    try:
        instant = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return instant.astimezone(dt.timezone.utc) if instant.tzinfo is not None else None


def _record(stamp, basis):
    return {'available_at': stamp.isoformat().replace('+00:00', 'Z') if stamp else None,
            'available_basis': basis}


def product_availability(metadata, *, archived=False):
    """Describe the evidence for when the exact observation was usable."""
    capture = _timestamp(metadata.get('acquired_utc') or metadata.get('datetime'))
    if capture is None:
        return _record(None, 'unknown')

    def known(*names):
        return [time for name in names if (time := _timestamp(metadata.get(name))) and time >= capture]

    publication = known('catalog_published_utc', 'published')
    generation = known('product_generation_time')
    if archived:
        catalog = publication + known('catalog_created')
        if catalog:
            return _record(max(catalog + generation), 'archive_catalog_and_generation' if generation else 'archive_catalog')
    elif metadata.get('source') == 's2':
        product_id = metadata.get('id') or metadata.get('item_id') or ''
        match = SAFE_GENERATION.fullmatch(product_id) if isinstance(product_id, str) else None
        if match:
            try:
                safe = dt.datetime.strptime(match[1], '%Y%m%dT%H%M%S').replace(tzinfo=dt.timezone.utc)
            except ValueError:
                safe = None
            if safe and safe >= capture:
                generation.append(safe)
        if publication or generation:
            basis = ('s2_safe_and_catalog' if publication and generation else
                     's2_catalog_published' if publication else 's2_safe_generation')
            return _record(max(publication + generation), basis)
    elif metadata.get('source') in ('hls-l30', 'hls-s30'):
        catalog = publication + known('catalog_revision_utc')
        processing = known('hls_processing_utc')
        if catalog:
            return _record(max(catalog + processing), 'hls_catalog_and_processing' if processing else 'hls_catalog_revision')
    local = known('downloaded_utc')
    return _record(local[0], 'local_import_confirmation') if local else _record(None, 'unknown')


def combined_availability(records):
    """A mosaic is usable after publication of all contributing product versions."""
    dates = [_timestamp(record.get('available_at')) for record in records]
    if not dates or any(stamp is None for stamp in dates):
        return _record(None, 'mosaic_unknown')
    return _record(max(dates), 'mosaic_latest_source')


def available_date(record):
    """Return the date when the exact version was available by Beijing day-end."""
    instant = _timestamp(record.get('available_at'))
    return instant.astimezone(BEIJING).date() if instant is not None else None
