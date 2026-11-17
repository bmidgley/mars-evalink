import random

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def _allocate_number(Station):
    for _ in range(32):
        number = random.randint(10**15, 10**16 - 1)
        if not Station.objects.filter(hardware_number=number).exists():
            return number
    raise RuntimeError('Could not allocate a unique synthetic hardware_number')


def link_browser_stations(apps, schema_editor):
    """Attach stations that used hardware_number=user.id to UserProfile.map_station."""
    User = apps.get_model(settings.AUTH_USER_MODEL)
    UserProfile = apps.get_model('evalink', 'UserProfile')
    Station = apps.get_model('evalink', 'Station')

    for user in User.objects.all().iterator():
        station = Station.objects.filter(hardware_number=user.id).first()
        if station is None:
            continue
        profile, _ = UserProfile.objects.get_or_create(user_id=user.id)
        station.hardware_number = _allocate_number(Station)
        station.station_type = 'browser'
        if station.hardware_node == 'na':
            station.hardware_node = f'browser-{user.id}'
        features = station.features or {}
        properties = features.get('properties') or {}
        properties['node_type'] = 'browser'
        features['properties'] = properties
        station.features = features
        station.save()
        profile.map_station = station
        profile.save(update_fields=['map_station'])


def unlink_browser_stations(apps, schema_editor):
    """Best-effort reverse: restore hardware_number to user.id when safe."""
    UserProfile = apps.get_model('evalink', 'UserProfile')
    Station = apps.get_model('evalink', 'Station')

    for profile in UserProfile.objects.exclude(map_station_id=None).select_related('map_station'):
        station = profile.map_station
        if station is None or station.station_type != 'browser':
            continue
        user_id = profile.user_id
        if Station.objects.filter(hardware_number=user_id).exclude(pk=station.pk).exists():
            continue
        station.hardware_number = user_id
        station.save(update_fields=['hardware_number'])
        profile.map_station = None
        profile.save(update_fields=['map_station'])


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('evalink', '0042_station_asset'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='map_station',
            field=models.ForeignKey(
                blank=True,
                db_index=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='owned_by_profiles',
                to='evalink.station',
            ),
        ),
        migrations.RunPython(link_browser_stations, unlink_browser_stations),
    ]
