import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from services import vector_export_service as v

class VectorTests(unittest.TestCase):
 @patch('services.vector_export_service.ee')
 @patch('services.vector_export_service.resolve',return_value='projects/etmodule/assets/classified_images/AllMines_RF_Classification_2015')
 @patch('services.vector_export_service.get_ee_credentials',return_value='credential')
 def test_native_grid_and_cache(self, auth, resolve, ee):
  ee.data.getAsset.return_value={'updateTime':'v1'}
  image=ee.Image.return_value.select.return_value
  image.projection.return_value.getInfo.return_value={'crs':'EPSG:32635','transform':[30,0,1,0,-30,2]}
  labels=image.toInt.return_value.rename.return_value
  ee.data.computeFeatures.return_value={'type':'FeatureCollection','features':[{'type':'Feature','properties':{'class':3},'geometry':{'type':'Polygon','coordinates':[]}}]}
  with tempfile.TemporaryDirectory() as tmp, patch.object(v,'CACHE_DIR',Path(tmp)):
   first=v.get_vectors('s','00000000000000000001','classification',2015)
   second=v.get_vectors('s','00000000000000000001','classification',2015)
  self.assertEqual(first['cache'],'miss'); self.assertEqual(second['cache'],'hit')
  self.assertEqual(first['polygon_count'],1)
  args=labels.reduceToVectors.call_args.kwargs
  self.assertEqual(args['crs'],'EPSG:32635');self.assertEqual(args['crsTransform'],[30,0,1,0,-30,2]);self.assertFalse(args['bestEffort'])
  self.assertEqual(labels.reduceToVectors.call_count,1)

if __name__=='__main__': unittest.main()

class VectorRetryTests(unittest.TestCase):
 def test_memory_retry_preserves_grid(self):
  import ee
  labels=MagicMock()
  with patch('services.vector_export_service.ee.data.computeFeatures', side_effect=[ee.EEException('User memory limit exceeded'),{'type':'FeatureCollection','features':[]}]):
   result=v._vectorize(labels,'roi','EPSG:32735',[30,0,0,0,-30,10000000])
  self.assertEqual(result['features'],[])
  calls=labels.reduceToVectors.call_args_list
  self.assertEqual([c.kwargs['tileScale'] for c in calls],[4,8])
  for c in calls:
   self.assertFalse(c.kwargs['bestEffort'])
   self.assertEqual(c.kwargs['crsTransform'],[30,0,0,0,-30,10000000])
 def test_non_memory_error_not_retried(self):
  import ee
  labels=MagicMock()
  with patch('services.vector_export_service.ee.data.computeFeatures', side_effect=ee.EEException('Permission denied')), self.assertRaises(ee.EEException):
   v._vectorize(labels,'roi','crs',[1,0,0,0,-1,0])
  self.assertEqual(labels.reduceToVectors.call_count,1)
 def test_error_message_classification(self):
  self.assertIn('memory limit',v._earth_engine_error(Exception('User memory limit exceeded')))
  self.assertIn('timed out',v._earth_engine_error(Exception('Computation timed out')))

class PaginationTests(unittest.TestCase):
 @staticmethod
 def feature(index):
  return {'type':'Feature','id':str(index),'properties':{'class':index % 16},'geometry':None}
 def test_pages_complete_without_missing_or_duplicate_features(self):
  pages=[{'type':'FeatureCollection','features':[self.feature(i) for i in range(start,end)], **({'nextPageToken':token} if token else {})} for start,end,token in [(0,1000,'a'),(1000,2000,'b'),(2000,2051,None)]]
  with patch('services.vector_export_service.ee.data.computeFeatures',side_effect=pages) as compute:
   result=v._fetch_feature_pages('collection')
  self.assertEqual([x['id'] for x in result['features']], [str(i) for i in range(2051)])
  self.assertEqual(compute.call_args_list[0].args[0],{'expression':'collection','pageSize':1000})
  self.assertEqual(compute.call_args_list[1].args[0]['pageToken'],'a')
  self.assertEqual(compute.call_args_list[2].args[0]['pageToken'],'b')
 def test_repeated_tokens_and_duplicate_ids_are_rejected(self):
  page={'type':'FeatureCollection','features':[],'nextPageToken':'same'}
  with patch('services.vector_export_service.ee.data.computeFeatures',side_effect=[page,page]), self.assertRaises(ValueError): v._fetch_feature_pages('collection')
  pages=[{'type':'FeatureCollection','features':[self.feature(1)],'nextPageToken':'a'},{'type':'FeatureCollection','features':[self.feature(1)]}]
  with patch('services.vector_export_service.ee.data.computeFeatures',side_effect=pages), self.assertRaises(ValueError): v._fetch_feature_pages('collection')
 def test_later_page_failure_is_not_returned_as_success(self):
  import ee
  pages=[{'type':'FeatureCollection','features':[self.feature(1)],'nextPageToken':'a'},ee.EEException('Page failure')]
  with patch('services.vector_export_service.ee.data.computeFeatures',side_effect=pages), self.assertRaises(ee.EEException): v._fetch_feature_pages('collection')

class PaginationCacheTests(unittest.TestCase):
 @patch('services.vector_export_service.ee')
 @patch('services.vector_export_service.resolve',return_value='asset')
 @patch('services.vector_export_service.get_ee_credentials',return_value='credential')
 def test_later_page_failure_leaves_no_cache(self, auth, resolve, ee):
  ee.EEException = __import__('ee').EEException
  ee.data.getAsset.return_value={'updateTime':'v1'}
  ee.Image.return_value.select.return_value.projection.return_value.getInfo.return_value={'crs':'EPSG:4326','transform':[1,0,0,0,-1,0]}
  ee.data.computeFeatures.side_effect=[{'type':'FeatureCollection','features':[{'type':'Feature','id':'1'}],'nextPageToken':'next'},ee.EEException('failed page')]
  with tempfile.TemporaryDirectory() as tmp, patch.object(v,'CACHE_DIR',Path(tmp)):
   with self.assertRaises(v.HTTPException): v.get_vectors('s','00000000000000000001','classification',2015)
   self.assertEqual(list(Path(tmp).iterdir()),[])
