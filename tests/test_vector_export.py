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
  labels.reduceToVectors.return_value.map.return_value.getInfo.return_value={'type':'FeatureCollection','features':[{'type':'Feature','properties':{'class':3},'geometry':{'type':'Polygon','coordinates':[]}}]}
  with tempfile.TemporaryDirectory() as tmp, patch.object(v,'CACHE_DIR',Path(tmp)):
   first=v.get_vectors('s','00000000000000000001','classification',2015)
   second=v.get_vectors('s','00000000000000000001','classification',2015)
  self.assertEqual(first['cache'],'miss'); self.assertEqual(second['cache'],'hit')
  self.assertEqual(first['polygon_count'],1)
  args=labels.reduceToVectors.call_args.kwargs
  self.assertEqual(args['crs'],'EPSG:32635');self.assertEqual(args['crsTransform'],[30,0,1,0,-30,2]);self.assertFalse(args['bestEffort'])
  self.assertEqual(labels.reduceToVectors.call_count,1)

if __name__=='__main__': unittest.main()
