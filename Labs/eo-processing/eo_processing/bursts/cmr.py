"""Recover missing CMR burst metadata without relaxing search completeness."""

import importlib
import logging
import re
from contextlib import contextmanager

from .io import atomic_json, digest, now

METADATA_POLICY = 'verified-concepts-source-slots-v1'


def select_burst_sources(features):
    """One deterministic source version per physical acquisition/burst slot."""
    slots, alternatives, candidates = {}, [], []
    for feature in features:
        p = feature['properties']
        name, url = p['fileID'], p['url']
        match = re.search(r'/(S1[A-Z]_[^/]+)/', url)
        if not match:
            raise RuntimeError(f'Cannot identify parent SLC for {name}')
        parent = match[1]
        key = (p['platform'], p['orbit'], p['polarization'], p['burst']['fullBurstID'])
        candidates.append((key, name))
        if key in slots:
            old_parent, old = slots[key]
            if old['properties']['fileID'].split('_')[3] != name.split('_')[3]:
                raise RuntimeError(f'Conflicting acquisition times for burst slot {key}')
            if parent == old_parent and old != feature:
                raise RuntimeError(f'Conflicting records for burst slot {key} within {parent}')
            if parent > old_parent:
                slots[key] = parent, feature
        else:
            slots[key] = parent, feature
    for key, name in candidates:
        kept = slots[key][1]['properties']['fileID']
        if kept != name:
            alternatives.append({'kept': kept, 'excluded': name})
    return [f for _, f in slots.values()], alternatives


def verified_product(module, session, url, meta, expected):
    concept = meta['concept-id']
    if not re.fullmatch(r'G\d+-ASF', concept):
        raise RuntimeError('Invalid CMR concept identity')
    response = session.get(url=url.split('/granules.')[0] + '/concepts/' + concept + '.umm_json',
                           timeout=module.INTERNAL.CMR_TIMEOUT, headers={'CMR-Search-After': None})
    response.raise_for_status()
    umm = response.json()
    if umm.get('GranuleUR') != expected:
        raise RuntimeError('CMR concept metadata identity differs from the search index')
    return module.as_ASFProduct({'meta': meta, 'umm': umm}, session=session)


def unique_download_bursts(result):
    """Validate the full result before collapsing identical CMR aliases."""
    result.raise_if_incomplete()
    unique, seen, aliases = [], {}, []
    for product in result:
        properties = product.properties
        name = properties.get('fileID')
        if not properties.get('burst') or not name:
            raise RuntimeError('Non-burst record in Sentinel-1 download search')
        payload = {'umm': product.umm, 'properties': properties, 'geometry': product.geometry}
        if name in seen:
            previous, previous_payload = seen[name]
            if payload != previous_payload:
                raise RuntimeError(f'Conflicting metadata for duplicate burst {name}; refusing to choose a record')
            aliases.append({'granule': name, 'kept': previous.meta, 'duplicate': product.meta,
                            'payload_checksum': digest(payload)})
        else:
            seen[name] = product, payload
            unique.append(product)
    report = {'returned_records': len(result), 'unique_bursts': len(unique), 'identical_aliases': aliases}
    # Preserve the SDK result type/options and its verified completeness state.
    result[:] = unique
    return result, report


@contextmanager
def checked_download_search(report_path, expected=None):
    """Check all burst2safe searches, including surrounding-burst searches."""
    import asf_search
    originals = {name: getattr(asf_search, name) for name in ('search', 'geo_search')}
    reports, seen = [], set()

    def wrap(original):
        def search(*args, **kwargs):
            result, report = unique_download_bursts(original(*args, **kwargs))
            features, variants = select_burst_sources([p.geojson() for p in result])
            names = {f['properties']['fileID'] for f in features}
            seen.update(names)
            result[:] = [p for p in result if p.properties['fileID'] in names]
            report['source_variants'] = variants
            report['selected_bursts'] = len(result)
            reports.append(report)
            atomic_json(report_path, {'at': now(), 'searches': reports})
            if report['identical_aliases']:
                print(f"Sentinel-1 download search: collapsed {len(report['identical_aliases'])} identical CMR alias(es); see {report_path}", flush=True)
            return result
        return search

    for name, original in originals.items():
        setattr(asf_search, name, wrap(original))
    try:
        yield
        if expected is not None and (missing := expected - seen):
            atomic_json(report_path, {'at': now(), 'searches': reports, 'missing': sorted(missing)})
            raise RuntimeError(f"{len(missing)} catalog burst(s) missing from the download search. See {report_path}")
    finally:
        for name, original in originals.items():
            setattr(asf_search, name, original)


def recover_page(module, session, url, translated_opts, sub_query_count, result):
    items, hits, cursor = result
    corrected = []
    for product in items:
        meta = product.meta
        if meta.get('collection-concept-id') == 'C2709161906-ASF' and meta.get('native-id') and meta['native-id'] != product.umm.get('GranuleUR'):
            product = verified_product(module, session, url, meta, meta['native-id'])
        corrected.append(product)
    repairs = sum(a is not b for a, b in zip(items, corrected, strict=True))
    if repairs:
        result = (corrected, hits, cursor)
    if repairs:
        logging.getLogger('asf_search').warning('Repaired %s mispaired Sentinel-1 CMR batch record(s) using verified individual concepts', repairs)
    items = corrected
    expected = min(module.INTERNAL.CMR_PAGE_SIZE, hits - sub_query_count)
    if len(items) >= expected or not url.endswith('/granules.umm_json'):
        return result
    # Same filters, order and incoming Search-After cursor, different response
    # representation. Never substitute a broader or date-excluding query.
    response = module.get_page(session=session, url=url.removesuffix('.umm_json') + '.json',
                               translated_opts=translated_opts)
    if response.headers.get('CMR-Timed-Out', '').lower() == 'true':
        raise RuntimeError('CMR recovery index timed out')
    entries = response.json()['feed']['entry']
    ids = [entry['id'] for entry in entries]
    if int(response.headers['CMR-Hits']) != hits or len(entries) != expected or len(set(ids)) != expected:
        raise RuntimeError('CMR recovery index count differs from the original search; refusing incomplete results')
    # Only this diagnosed Sentinel-1 burst collection is eligible. Other
    # sensors retain the SDK's original incomplete-result handling.
    if any(entry.get('collection_concept_id') != 'C2709161906-ASF' for entry in entries):
        return result
    existing = {item.meta['concept-id']: item for item in items}
    if not set(existing) <= set(ids) or len(existing) != len(items):
        raise RuntimeError('CMR recovery index identities differ from the original page')
    recovered = []
    for entry in entries:
        concept = entry['id']
        if concept in existing and existing[concept].umm.get('GranuleUR') == entry['title']:
            recovered.append(existing[concept])
            continue
        meta = {'concept-id': concept, 'collection-concept-id': entry['collection_concept_id'], 'native-id': entry['title']}
        product = verified_product(module, session, url, meta, entry['title'])
        if not product.properties.get('burst', {}).get('fullBurstID') or not product.properties.get('url'):
            raise RuntimeError('Recovered CMR record lacks burst identity or download URL')
        recovered.append(product)
    logging.getLogger('asf_search').warning('Recovered %s missing Sentinel-1 burst record(s) using CMR index and individual metadata; verified all %s page identities', len(recovered) - len(items), expected)
    return recovered, hits, response.headers.get('CMR-Search-After')


@contextmanager
def reliable_burst_search():
    """Scope the SDK adapter to controller searches and native downloads."""
    module = importlib.import_module('asf_search.search.search_generator')
    original = module.query_cmr

    def query(session, url, translated_opts, sub_query_count):
        result = original(session, url, translated_opts, sub_query_count)
        return recover_page(module, session, url, translated_opts, sub_query_count, result)

    module.query_cmr = query
    try:
        yield
    finally:
        module.query_cmr = original
