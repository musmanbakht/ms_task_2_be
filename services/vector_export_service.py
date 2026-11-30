"""Native-grid polygonisation for cartographic export only."""
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
import ee
from fastapi import HTTPException
from services.ee_auth import get_ee_credentials
from services.hotspot_service import YEARS, load_geojson
from services.change_detection_service import resolve, GRID, TRANSFORM
from services.classification_service import _load_classification_stats

CONFIG_VERSION = 'native-grid-v2'
CACHE_DIR = Path(os.getenv('MAP_VECTOR_CACHE_DIR', Path(__file__).resolve().parent.parent / 'classification_stats' / 'vector_cache'))
_LOCK = threading.Lock()  # Serialize EE initialization and avoid duplicate in-process work.
MAX_RESPONSE_BYTES = 40 * 1024 * 1024

def _fetch_feature_pages(collection):
    """Read all server pages; never return a partial collection."""
    features = []
    seen_tokens = set()
    seen_ids = set()
    page_token = None
    encoded_size = len(b'{"type":"FeatureCollection","features":[]}')
    while True:
        params = {'expression': collection, 'pageSize': 1000}
        if page_token is not None:
            params['pageToken'] = page_token
        page = ee.data.computeFeatures(params)
        if not isinstance(page, dict) or page.get('type') != 'FeatureCollection' or not isinstance(page.get('features'), list):
            raise ValueError('Earth Engine returned an invalid feature page.')
        for feature in page['features']:
            if not isinstance(feature, dict) or feature.get('type') != 'Feature':
                raise ValueError('Earth Engine returned an invalid feature.')
            feature_id = feature.get('id')
            if feature_id not in (None, ""):
                if feature_id in seen_ids:
                    raise ValueError('Earth Engine returned a duplicate feature ID during pagination.')
                seen_ids.add(feature_id)
            encoded_size += len(json.dumps(feature, separators=(',', ':'), allow_nan=False).encode()) + 1
            if encoded_size > MAX_RESPONSE_BYTES:
                raise HTTPException(413, 'Vector data is too large to export. Try raster mode.')
            features.append(feature)
        next_token = page.get('nextPageToken')
        if not next_token:
            break
        if not isinstance(next_token, str) or next_token in seen_tokens:
            raise ValueError('Earth Engine returned an invalid or repeated page token.')
        seen_tokens.add(next_token)
        page_token = next_token
    return {'type': 'FeatureCollection', 'features': features}


def _vectorize(labels, roi, crs, transform):
    # A memory-limit retry starts pagination again from the first page.
    for tile_scale in (4, 8, 16):
        try:
            collection = labels.reduceToVectors(
                geometry=roi, geometryType='polygon', crs=crs,
                crsTransform=transform, bestEffort=False, eightConnected=False,
                labelProperty='class', maxPixels=100000000, tileScale=tile_scale,
                geometryInNativeProjection=False,
            ).map(lambda feature: feature.intersection(roi, 0.01))
            return _fetch_feature_pages(collection)
        except ee.EEException as exc:
            message = str(exc).lower()
            if 'memory limit' not in message or tile_scale == 16:
                raise
            logging.warning('Vector export hit an Earth Engine memory limit; retrying with smaller tiles.')


def _earth_engine_error(exc):
    message = str(exc).lower()
    if 'memory limit' in message:
        return 'Earth Engine exceeded its memory limit while vectorising this mine, even after retrying with smaller tiles.'
    if 'timed out' in message or 'deadline exceeded' in message or 'timeout' in message:
        return 'Earth Engine timed out while vectorising this mine. Retry or use raster mode.'
    if 'permission' in message or 'access denied' in message or 'not authorized' in message:
        return 'Earth Engine denied access to a required classification asset. Check the connected account and asset permissions.'
    if 'too many pixels' in message or 'maxpixels' in message:
        return 'Earth Engine reported too many pixels for this mine at the original analysis resolution.'
    return 'Earth Engine could not vectorise this map. Check the backend log for the underlying error.'


def get_vectors(session_id, mine_id, analysis, year=None):
    if analysis not in ('classification', 'change') or (analysis == 'classification' and year not in YEARS):
        raise HTTPException(400, 'Invalid vector analysis or year.')
    mine = next((m for m in load_geojson() if m['mine_id'] == mine_id), None)
    if not mine:
        raise HTTPException(404, 'Mine ROI not found.')
    credentials = get_ee_credentials(session_id)
    with _LOCK:
        start = time.monotonic()
        try:
            ee.Initialize(credentials=credentials, project='etmodule')
            years = [year] if analysis == 'classification' else [2000, 2023]
            assets = [resolve(y) for y in years]
            metadata = [ee.data.getAsset(asset) for asset in assets]
            # Do not cache without a reliable asset version marker.
            versions = [m.get('updateTime') or m.get('etag') for m in metadata]
            cacheable = all(versions)
            fingerprint = {'mine_id':mine_id,'roi':mine['geometry'],'analysis':analysis,'years':years,'assets':assets,'versions':versions,'config':CONFIG_VERSION}
            key = hashlib.sha256(json.dumps(fingerprint,sort_keys=True).encode()).hexdigest()
            path = CACHE_DIR / f'{key}.geojson'
            stats = _load_classification_stats(year, mine_id) if analysis == 'classification' else None
            statistics = stats['records'][0] if stats and stats.get('records') else None
            if cacheable and path.is_file():
                raw = path.read_bytes()
                if len(raw) <= MAX_RESPONSE_BYTES:
                    data = json.loads(raw)
                    logging.info('Map vector export cache hit type=%s year=%s mine=%s polygons=%s bytes=%s', analysis, year, mine_id, len(data['features']), len(raw))
                    return {'statistics':statistics,'geojson':data,'asset_ids':assets,'cache':'hit','polygon_count':len(data['features']),'response_bytes':len(raw),'processing_seconds':round(time.monotonic()-start,3)}
            image = ee.Image(assets[0]).select('classification')
            if analysis == 'classification':
                projection = image.projection().getInfo()
                crs, transform = projection['crs'], projection['transform']
                labels = image.toInt().rename('class')
            else:
                other = ee.Image(assets[1]).select('classification')
                labels = image.multiply(4).add(other).updateMask(image.mask().And(other.mask())).toInt().rename('class')
                # Match the existing change detection comparison grid exactly.
                crs, transform = GRID, TRANSFORM
            roi = ee.Geometry(mine['geometry'])
            vectors = _vectorize(labels, roi, crs, transform)
            raw = json.dumps(vectors,separators=(',',':'),allow_nan=False).encode()
            if len(raw) > MAX_RESPONSE_BYTES:
                raise HTTPException(413, 'Vector data is too large to export. Try raster mode.')
            if not vectors.get('features'):
                raise HTTPException(422, 'No valid polygons were found in the selected mine.')
            if cacheable:
                CACHE_DIR.mkdir(parents=True,exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=CACHE_DIR,delete=False) as f:
                    f.write(raw); temp=f.name
                os.replace(temp,path)
            info={'statistics':statistics,'geojson':vectors,'asset_ids':assets,'cache':'miss' if cacheable else 'disabled_missing_asset_version','polygon_count':len(vectors['features']),'response_bytes':len(raw),'processing_seconds':round(time.monotonic()-start,3),'projection':{'crs':crs,'transform':transform}}
            logging.info('Map vector export type=%s year=%s mine=%s cache=%s polygons=%s bytes=%s seconds=%s',analysis,year,mine_id,info['cache'],info['polygon_count'],info['response_bytes'],info['processing_seconds'])
            return info
        except HTTPException: raise
        except Exception as exc:
            logging.exception('Map vectorisation failed')
            raise HTTPException(502, _earth_engine_error(exc)) from exc
