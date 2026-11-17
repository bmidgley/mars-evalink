import json

from django.contrib.auth.models import User
from django.test import Client, TestCase

from .models import Hardware, Station, StationProfile, UserProfile


class PointEndpointTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username='mapuser', password='testpass123')
        self.hardware = Hardware.objects.create(
            name='tbeam',
            hardware_type=6,
            station_type='infrastructure',
        )
        self.station_profile = StationProfile.objects.create(
            name='default',
            configuration={'firmware': '2.2.17'},
            compatible_firmwares=['2.2.17'],
        )

    def _post_point(self, lat=40.0, lon=-105.0, altitude=1500):
        return self.client.post(
            '/point',
            data=json.dumps({
                'latitude': lat,
                'longitude': lon,
                'altitude': altitude,
            }),
            content_type='application/json',
        )

    def test_point_creates_owned_browser_station_with_synthetic_id(self):
        self.client.login(username='mapuser', password='testpass123')
        response = self._post_point()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['stored'], 'ok')

        profile = UserProfile.objects.get(user=self.user)
        self.assertIsNotNone(profile.map_station_id)
        station = profile.map_station
        self.assertEqual(station.station_type, 'browser')
        self.assertEqual(station.hardware_node, f'browser-{self.user.id}')
        self.assertNotEqual(station.hardware_number, self.user.id)
        self.assertGreaterEqual(station.hardware_number, 10**15)
        self.assertEqual(station.last_position.latitude, 40.0)
        self.assertEqual(station.last_position.longitude, -105.0)

    def test_point_reuses_map_station(self):
        self.client.login(username='mapuser', password='testpass123')
        self._post_point(40.0, -105.0)
        profile = UserProfile.objects.get(user=self.user)
        first_station_id = profile.map_station_id
        first_hardware_number = profile.map_station.hardware_number

        response = self._post_point(40.1, -105.1)
        self.assertEqual(response.status_code, 200)

        profile.refresh_from_db()
        self.assertEqual(profile.map_station_id, first_station_id)
        self.assertEqual(profile.map_station.hardware_number, first_hardware_number)
        self.assertEqual(Station.objects.filter(station_type='browser').count(), 1)
        self.assertEqual(profile.map_station.last_position.latitude, 40.1)
        self.assertEqual(profile.map_station.last_position.longitude, -105.1)

    def test_point_does_not_overwrite_mesh_station_with_matching_user_id(self):
        mesh = Station.objects.create(
            name='Mesh Node',
            short_name='MESH',
            hardware=self.hardware,
            station_profile=self.station_profile,
            hardware_node='!abcd1234',
            hardware_number=self.user.id,
            station_type='active',
            features={
                'type': 'Feature',
                'geometry': {'type': 'Point', 'coordinates': [-110.0, 38.0]},
                'properties': {'name': 'Mesh Node', 'node_type': 'active'},
            },
        )
        self.client.login(username='mapuser', password='testpass123')
        response = self._post_point(40.0, -105.0)
        self.assertEqual(response.status_code, 200)

        mesh.refresh_from_db()
        self.assertEqual(mesh.hardware_number, self.user.id)
        self.assertIsNone(mesh.last_position)

        profile = UserProfile.objects.get(user=self.user)
        self.assertNotEqual(profile.map_station_id, mesh.id)
        self.assertEqual(profile.map_station.station_type, 'browser')
        self.assertNotEqual(profile.map_station.hardware_number, self.user.id)
