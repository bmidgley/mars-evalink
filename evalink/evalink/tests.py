from django.test import TestCase, Client
from django.contrib.auth.models import User, Group
from django.urls import reverse
from django.utils import timezone
from datetime import datetime, timedelta
import json
import os
import uuid
from unittest.mock import patch
from .models import Campus, Export, Station, Hardware, Geofence, StationProfile
from .test_mqtt_utils import mock_mqtt_client, create_test_mqtt_message
from . import handler


class FeaturesEndpointTestCase(TestCase):
    def setUp(self):
        """Set up test data for features endpoint tests"""
        self.client = Client()
        
        # Create test user
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123'
        )
        
        # Create test campus
        self.campus = Campus.objects.create(
            name='Test Campus',
            latitude=40.0,
            longitude=-105.0,
            time_zone='America/Denver'
        )
        
        # Create test geofence
        self.geofence = Geofence.objects.create(
            latitude1=39.9,
            longitude1=-105.1,
            latitude2=40.1,
            longitude2=-104.9
        )
        self.campus.inner_geofence = self.geofence
        self.campus.save()
        
        # Create test hardware
        self.hardware = Hardware.objects.create(
            name='Test Hardware',
            hardware_type=1,
            station_type='test'
        )
        
        # Create test station profile
        self.station_profile = StationProfile.objects.create(
            name='Test Profile',
            configuration={},
            compatible_firmwares=['1.0.0']
        )
        
        # Create test stations
        self.station1 = Station.objects.create(
            name='Test Station 1',
            short_name='TS1',
            hardware=self.hardware,
            hardware_node='node1',
            hardware_number=12345,
            station_type='active',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-105.0, 40.0]
                },
                'properties': {
                    'name': 'Test Station 1'
                }
            },
            updated_at=timezone.now()
        )
        
        self.station2 = Station.objects.create(
            name='Test Station 2',
            short_name='TS2',
            hardware=self.hardware,
            hardware_node='node2',
            hardware_number=12346,
            station_type='ignore',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-105.05, 40.05]
                },
                'properties': {
                    'name': 'Test Station 2'
                }
            },
            updated_at=timezone.now() - timedelta(days=35)  # Old station
        )
        
        # Create full-history group
        self.full_history_group = Group.objects.create(name='full-history')

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_with_authentication(self):
        """Test that authenticated users can access features.json"""
        # Login user
        self.client.login(username='testuser', password='testpass123')
        
        # Make request to features endpoint
        response = self.client.get('/features.json')
        
        # Assert response
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        
        # Parse response data
        data = json.loads(response.content)
        
        # Assert response structure
        self.assertIn('type', data)
        self.assertEqual(data['type'], 'FeatureCollection')
        self.assertIn('features', data)
        self.assertIsInstance(data['features'], list)
        
        # Assert that only recent stations are included (not the old one)
        station_names = [f['properties'].get('name') for f in data['features']]
        self.assertIn('Test Station 1', station_names)
        self.assertNotIn('Test Station 2', station_names)
        
        # Assert station data
        feature = next(f for f in data['features'] if f['properties'].get('name') == 'Test Station 1')
        self.assertIn('type', feature)
        self.assertEqual(feature['type'], 'Feature')
        self.assertIn('geometry', feature)
        self.assertIn('properties', feature)
        
        # Assert properties
        properties = feature['properties']
        self.assertIn('hardware_number', properties)
        self.assertIn('hardware_node', properties)
        self.assertIn('id', properties)
        self.assertIn('days_old', properties)
        self.assertIn('hours_old', properties)
        self.assertIn('distance', properties)
        
        # Assert distance calculation (should be 0 for station inside geofence)
        self.assertEqual(properties['distance'], 0)

    def test_features_endpoint_without_authentication(self):
        """Test that unauthenticated users are redirected to login"""
        # Make request without authentication
        response = self.client.get('/features.json')
        
        # Assert redirect to login
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response.url)

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_with_full_history_permission(self):
        """Test that users with full-history permission see all stations"""
        # Add user to full-history group
        self.user.groups.add(self.full_history_group)
        
        # Login user
        self.client.login(username='testuser', password='testpass123')
        
        # Make request to features endpoint
        response = self.client.get('/features.json')
        
        # Assert response
        self.assertEqual(response.status_code, 200)
        
        # Parse response data
        data = json.loads(response.content)
        
        # Assert that both stations are included (including old one)
        station_names = [f['properties'].get('name') for f in data['features']]
        self.assertIn('Test Station 1', station_names)
        self.assertIn('Test Station 2', station_names)

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_station_outside_geofence(self):
        """Test distance calculation for stations outside geofence"""
        # Create station outside geofence
        station_outside = Station.objects.create(
            name='Outside Station',
            short_name='OS',
            hardware=self.hardware,
            hardware_node='node3',
            hardware_number=12347,
            station_type='person',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-106.0, 41.0]  # Outside geofence
                },
                'properties': {
                    'name': 'Outside Station'
                }
            },
            updated_at=timezone.now()
        )
        
        # Login user
        self.client.login(username='testuser', password='testpass123')
        
        # Make request to features endpoint
        response = self.client.get('/features.json')
        
        # Assert response
        self.assertEqual(response.status_code, 200)
        
        # Parse response data
        data = json.loads(response.content)
        
        # Find the outside station
        outside_feature = None
        for feature in data['features']:
            if feature['properties'].get('name') == 'Outside Station':
                outside_feature = feature
                break
        
        # Assert distance calculation (should be 1 for station outside geofence)
        self.assertIsNotNone(outside_feature)
        self.assertEqual(outside_feature['properties']['distance'], 1)
        self.assertTrue(outside_feature['properties']['on_eva'])

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_on_eva_requires_outer_geofence(self):
        """Nodes outside outer geofence are omitted; on_eva only outside inner fence"""
        outer_geofence = Geofence.objects.create(
            latitude1=39.5,
            longitude1=-105.5,
            latitude2=40.5,
            longitude2=-104.5,
        )
        self.campus.outer_geofence = outer_geofence
        self.campus.save()

        eva_station = Station.objects.create(
            name='EVA Station',
            short_name='EVA',
            hardware=self.hardware,
            hardware_node='node_eva',
            hardware_number=12349,
            station_type='person',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-105.0, 40.2],
                },
                'properties': {
                    'name': 'EVA Station',
                },
            },
            updated_at=timezone.now(),
        )
        Station.objects.create(
            name='Far Station',
            short_name='FAR',
            hardware=self.hardware,
            hardware_node='node_far',
            hardware_number=12350,
            station_type='active',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-106.0, 41.0],
                },
                'properties': {
                    'name': 'Far Station',
                },
            },
            updated_at=timezone.now(),
        )

        self.client.login(username='testuser', password='testpass123')
        response = self.client.get('/features.json')
        self.assertEqual(response.status_code, 200)

        features_by_name = {
            feature['properties']['name']: feature
            for feature in json.loads(response.content)['features']
        }

        self.assertIn('EVA Station', features_by_name)
        self.assertTrue(features_by_name['EVA Station']['properties']['on_eva'])
        self.assertEqual(features_by_name['EVA Station']['properties']['distance'], 1)
        self.assertNotIn('Far Station', features_by_name)

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_uses_user_campus_outer_geofence(self):
        """Filter by the user's profile campus outer geofence, not only CAMPUS env"""
        other_campus = Campus.objects.create(
            name='Other Campus',
            latitude=50.0,
            longitude=-110.0,
            time_zone='America/Denver',
        )
        other_outer = Geofence.objects.create(
            latitude1=49.5,
            longitude1=-110.5,
            latitude2=50.5,
            longitude2=-109.5,
        )
        other_campus.outer_geofence = other_outer
        other_campus.save()

        Station.objects.create(
            name='Near Other Campus',
            short_name='NOC',
            hardware=self.hardware,
            hardware_node='node_noc',
            hardware_number=12360,
            station_type='active',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-110.0, 50.0],
                },
                'properties': {
                    'name': 'Near Other Campus',
                },
            },
            updated_at=timezone.now(),
        )

        from .models import UserProfile
        UserProfile.objects.create(user=self.user, campus=other_campus)

        self.client.login(username='testuser', password='testpass123')
        response = self.client.get('/features.json')
        self.assertEqual(response.status_code, 200)

        features_by_name = {
            feature['properties']['name']: feature
            for feature in json.loads(response.content)['features']
        }

        # Test Campus station is outside Other Campus outer geofence
        self.assertNotIn('Test Station 1', features_by_name)
        self.assertIn('Near Other Campus', features_by_name)

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_non_person_not_on_eva(self):
        """Only person stations get on_eva; antenna and infrastructure do not"""
        Station.objects.create(
            name='Infra Station',
            short_name='INF',
            hardware=self.hardware,
            hardware_node='node_infra',
            hardware_number=12351,
            station_type='infrastructure',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-106.0, 41.0],
                },
                'properties': {
                    'name': 'Infra Station',
                    'node_type': 'infrastructure',
                },
            },
            updated_at=timezone.now(),
        )
        Station.objects.create(
            name='Antenna Station',
            short_name='ANT',
            hardware=self.hardware,
            hardware_node='node_antenna',
            hardware_number=12352,
            station_type='antenna',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [-106.1, 41.1],
                },
                'properties': {
                    'name': 'Antenna Station',
                    'node_type': 'antenna',
                },
            },
            updated_at=timezone.now(),
        )

        self.client.login(username='testuser', password='testpass123')
        response = self.client.get('/features.json')
        self.assertEqual(response.status_code, 200)

        features_by_name = {
            feature['properties']['name']: feature
            for feature in json.loads(response.content)['features']
        }

        self.assertEqual(features_by_name['Infra Station']['properties']['distance'], 1)
        self.assertFalse(features_by_name['Infra Station']['properties']['on_eva'])
        self.assertEqual(features_by_name['Antenna Station']['properties']['distance'], 1)
        self.assertFalse(features_by_name['Antenna Station']['properties']['on_eva'])

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_station_without_coordinates(self):
        """Test that stations without valid coordinates are excluded"""
        # Create station with invalid coordinates
        station_invalid = Station.objects.create(
            name='Invalid Station',
            short_name='IS',
            hardware=self.hardware,
            hardware_node='node4',
            hardware_number=12348,
            station_type='active',
            station_profile=self.station_profile,
            features={
                'type': 'Feature',
                'geometry': {
                    'type': 'Point',
                    'coordinates': [0, 0]  # Invalid coordinates
                },
                'properties': {
                    'name': 'Invalid Station'
                }
            },
            updated_at=timezone.now()
        )
        
        # Login user
        self.client.login(username='testuser', password='testpass123')
        
        # Make request to features endpoint
        response = self.client.get('/features.json')
        
        # Assert response
        self.assertEqual(response.status_code, 200)
        
        # Parse response data
        data = json.loads(response.content)
        
        # Assert that invalid station is not included
        station_names = [f['properties'].get('name') for f in data['features']]
        self.assertNotIn('Invalid Station', station_names)

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_station_without_features(self):
        """Test that stations without features are excluded"""
        # Create station without features
        station_no_features = Station.objects.create(
            name='No Features Station',
            short_name='NFS',
            hardware=self.hardware,
            hardware_node='node5',
            hardware_number=12349,
            station_type='active',
            station_profile=self.station_profile,
            features=None,
            updated_at=timezone.now()
        )
        
        # Login user
        self.client.login(username='testuser', password='testpass123')
        
        # Make request to features endpoint
        response = self.client.get('/features.json')
        
        # Assert response
        self.assertEqual(response.status_code, 200)
        
        # Parse response data
        data = json.loads(response.content)
        
        # Assert that station without features is not included
        station_names = [f['properties'].get('name') for f in data['features']]
        self.assertNotIn('No Features Station', station_names)

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_features_endpoint_campus_without_geofence(self):
        """Test behavior when campus has no geofence"""
        # Remove geofence from campus
        self.campus.inner_geofence = None
        self.campus.save()
        
        # Login user
        self.client.login(username='testuser', password='testpass123')
        
        # Make request to features endpoint
        response = self.client.get('/features.json')
        
        # Assert response
        self.assertEqual(response.status_code, 200)
        
        # Parse response data
        data = json.loads(response.content)
        
        # Assert that features are still returned (without distance calculation)
        self.assertGreater(len(data['features']), 0)
        
        # Check that distance is not calculated when no geofence exists
        feature = data['features'][0]
        self.assertNotIn('distance', feature['properties'])

    def test_features_endpoint_invalid_campus(self):
        """Test behavior when CAMPUS environment variable doesn't match any campus"""
        # Set invalid campus name
        with patch.dict(os.environ, {'CAMPUS': 'Non-existent Campus'}):
            # Login user
            self.client.login(username='testuser', password='testpass123')
            
            # Make request to features endpoint - should raise Campus.DoesNotExist
            with self.assertRaises(Exception) as context:
                response = self.client.get('/features.json')
            
            # Verify the exception is Campus.DoesNotExist
            self.assertIn('Campus matching query does not exist', str(context.exception))

    @mock_mqtt_client()
    def test_mqtt_functionality_with_mock(self):
        """Test that MQTT functionality works with mocked client"""
        # This test demonstrates how to test MQTT-dependent code
        # The @mock_mqtt_client decorator ensures no real MQTT connections are made
        
        # Test that we can create MQTT messages
        test_message = create_test_mqtt_message(
            message_type='text',
            payload={'text': 'Hello from test'},
            from_node=12345
        )
        
        # Verify message structure
        self.assertIn('type', test_message)
        self.assertIn('payload', test_message)
        self.assertIn('from', test_message)
        self.assertIn('timestamp', test_message)
        self.assertEqual(test_message['type'], 'text')
        self.assertEqual(test_message['from'], 12345)


class NodeinfoHandlerTestCase(TestCase):
    def setUp(self):
        self.campus = Campus.objects.create(
            name='Test Campus',
            latitude=40.0,
            longitude=-105.0,
            time_zone='America/Denver',
        )
        self.hardware = Hardware.objects.create(
            name='Test Hardware',
            hardware_type=4,
            station_type='rover',
        )
        self.station_profile = StationProfile.objects.create(
            name='Test Profile',
            configuration={},
            compatible_firmwares=['1.0.0'],
        )
        self.station = Station.objects.create(
            name='Old Long Name',
            short_name='OLD',
            hardware=self.hardware,
            hardware_node='!abcdef01',
            hardware_number=12345,
            station_type='rover',
            station_profile=self.station_profile,
            features={'type': 'Feature', 'properties': {'name': 'Old Long Name'}, 'geometry': {'type': 'Point'}},
        )

    @patch.dict(os.environ, {'CAMPUS': 'Test Campus'})
    def test_nodeinfo_updates_short_name(self):
        message = create_test_mqtt_message(
            message_type='nodeinfo',
            payload={
                'hardware': 4,
                'id': '!abcdef01',
                'longname': 'New Long Name',
                'shortname': 'NEW',
            },
            from_node=12345,
        )
        handler.process_message(message)
        self.station.refresh_from_db()
        self.assertEqual(self.station.name, 'New Long Name')
        self.assertEqual(self.station.short_name, 'NEW')


class BootstrapExportTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='ada',
            password='testpass123',
            email='a@b.co',
            first_name='Ada',
            last_name='Lovelace',
        )
        self.inner = Geofence.objects.create(
            latitude1=12.34,
            longitude1=45.67,
            latitude2=12.50,
            longitude2=45.90,
        )
        self.outer = Geofence.objects.create(
            latitude1=12.00,
            longitude1=45.00,
            latitude2=13.00,
            longitude2=46.00,
        )
        self.campus = Campus.objects.create(
            name='MDRS',
            latitude=38.4065,
            longitude=-110.7919,
            altitude=1370.5,
            mailing_address='Hanksville, UT',
            inner_geofence=self.inner,
            outer_geofence=self.outer,
            time_zone='America/Denver',
        )
        self.export = Export.objects.create(user=self.user, campus=self.campus)

    def test_bootstrap_returns_user_and_campus(self):
        response = self.client.get(reverse('bootstrap', args=[self.export.uuid]))
        self.assertEqual(response.status_code, 200)
        json_response = self.client.get(f'/bootstrap/{self.export.uuid}.json')
        self.assertEqual(json_response.status_code, 200)
        self.assertEqual(json_response.json()['user']['logname'], 'ada')
        data = response.json()
        self.assertEqual(data['user'], {
            'name': 'Ada Lovelace',
            'email': 'a@b.co',
            'logname': 'ada',
        })
        campus = data['campus']
        self.assertEqual(campus['name'], 'MDRS')
        self.assertEqual(campus['latitude'], 38.4065)
        self.assertEqual(campus['longitude'], -110.7919)
        self.assertEqual(campus['altitude'], 1370.5)
        self.assertEqual(campus['mailing_address'], 'Hanksville, UT')
        self.assertEqual(campus['time_zone'], 'America/Denver')
        self.assertEqual(campus['inner_geofence'], {
            'latitude1': 12.34,
            'longitude1': 45.67,
            'latitude2': 12.50,
            'longitude2': 45.90,
        })
        self.assertEqual(campus['outer_geofence']['latitude1'], 12.00)
        self.assertTrue(campus['updated_at'])

    def test_bootstrap_unknown_uuid_is_404(self):
        response = self.client.get(reverse('bootstrap', args=['11111111-1111-1111-1111-111111111111']))
        self.assertEqual(response.status_code, 404)

    def test_export_uuid_is_generated(self):
        self.assertIsNotNone(self.export.uuid)
        other = Export.objects.create(user=self.user, campus=self.campus)
        self.assertNotEqual(self.export.uuid, other.uuid)

    def test_admin_form_saves_the_uuid_it_shows(self):
        from evalink.admin import ExportAdminForm
        shown = uuid.uuid4()
        form = ExportAdminForm(data={
            'uuid': str(shown),
            'user': self.user.pk,
            'campus': self.campus.pk,
            'start_date': '',
            'end_date': '',
        })
        self.assertTrue(form.is_valid(), form.errors)
        export = form.save()
        self.assertEqual(export.uuid, shown)
        self.assertEqual(str(self.campus), 'MDRS')
