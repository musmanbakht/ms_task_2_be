import unittest
from unittest.mock import patch, MagicMock
from services import saved_classification_service as service
from services import hotspot_service

class SavedClassificationTests(unittest.TestCase):
    def setUp(self):
        service._cache.clear()

    @patch('services.saved_classification_service.get_ee_credentials', return_value='credentials')
    @patch('services.saved_classification_service.ee')
    def test_new_raster_path_and_updated_statistics(self, ee, auth):
        ee.data.getAsset.return_value = {'name': 'asset'}
        ee.Image.return_value.select.return_value.projection.return_value.getInfo.return_value = {'crs':'EPSG:4326','transform':[30,0,1,0,-30,2]}
        image = ee.Image.return_value.select.return_value.clip.return_value
        image.getMapId.return_value = {'tile_fetcher': MagicMock(url_format='tile')}
        result = service.get_saved_classification(2015, 'session')
        path = hotspot_service.ROOT + 'classified_images/AllMines_RF_Classification_2015'
        ee.data.getAsset.assert_called_once_with(path)
        self.assertEqual(result['asset'], path)
        self.assertEqual(result['native_crs'], 'EPSG:4326')
        self.assertEqual(result['native_transform'], [30,0,1,0,-30,2])
        self.assertEqual(service.get_saved_classification(2015, 'session')['native_crs'], 'EPSG:4326')
        self.assertEqual(result['statistics'][0]['mining_sampling_method'], 'percentile_inset')
        self.assertEqual(len(result['statistics_by_year']), 6)
        self.assertEqual(result['statistics_by_year']['2000'][0]['mining_polygon_source_year'], 2005)

    @patch('services.saved_classification_service.get_ee_credentials', return_value='credentials')
    @patch('services.saved_classification_service.ee')
    def test_projection_failure_keeps_map_available(self, ee, auth):
        ee.data.getAsset.return_value = {'name': 'asset'}
        image = ee.Image.return_value.select.return_value
        image.projection.return_value.getInfo.side_effect = RuntimeError('projection unavailable')
        image.clip.return_value.getMapId.return_value = {'tile_fetcher': MagicMock(url_format='tile')}
        result = service.get_saved_classification(2023, 'session')
        self.assertIsNone(result['native_crs'])
        self.assertEqual(result['tile_url'], 'tile')

    @patch('services.saved_classification_service.get_ee_credentials', return_value='credentials')
    @patch('services.saved_classification_service.ee')
    def test_legacy_fallback(self, ee, auth):
        ee.data.getAsset.side_effect = [None, {'name': 'asset'}]
        ee.Image.return_value.select.return_value.projection.return_value.getInfo.return_value = {'crs':'EPSG:32735'}
        ee.Image.return_value.select.return_value.clip.return_value.getMapId.return_value = {'tile_fetcher': MagicMock(url_format='tile')}
        result = service.get_saved_classification(2015, 'session')
        self.assertEqual(result['asset'], hotspot_service.ROOT + 'AllMines_RF_Classification_2015')

if __name__ == '__main__': unittest.main()
