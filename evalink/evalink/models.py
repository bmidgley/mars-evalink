from datetime import timezone as datetime_timezone
import random
import uuid

from django.db import models
from django.conf import settings
from django.contrib.auth.models import User

from django.utils import timezone
from django.contrib.postgres.fields import ArrayField
from django.db.models.query import QuerySet

class StationProfile(models.Model):
    name = models.CharField(max_length=255, db_index=True)
    configuration = models.JSONField()
    compatible_firmwares = ArrayField(
        models.CharField(null=False, max_length=100),
        null=False,
        default=list,
    )

class Hardware(models.Model):
    name = models.CharField(max_length=255, db_index=True)
    hardware_type = models.IntegerField(unique=False)
    station_type = models.CharField(max_length=255)
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['station_type', 'hardware_type'], name='unique_station_type_hardware_type'),
        ]
class Station(models.Model):
    station_profile = models.ForeignKey(StationProfile, on_delete=models.SET_NULL, null=True, db_index=True)
    last_position = models.ForeignKey("PositionLog", related_name='last_position', on_delete=models.SET_NULL, null=True, db_index=True)
    firmware = models.CharField(null=True, blank=True, max_length=100)
    hardware = models.ForeignKey(Hardware, on_delete=models.SET_NULL, null=True, db_index=True)
    name = models.CharField(max_length=255, db_index=True)
    short_name = models.CharField(max_length=255)
    configuration = models.JSONField(null=True, blank=True)
    features = models.JSONField(null=True, blank=True)
    hardware_node = models.CharField(max_length=64, db_index=True, null=False)
    hardware_number = models.BigIntegerField(db_index=True, unique=True)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)
    station_type = models.CharField(max_length=255)
    asset = models.CharField(max_length=255, null=True, blank=True)
    def outside(self, fence):
        return self.last_position and fence.outside(self.last_position.latitude, self.last_position.longitude)


def allocate_synthetic_hardware_number():
    """Unique hardware_number outside the typical Meshtastic node-ID range."""
    for _ in range(32):
        number = random.randint(10**15, 10**16 - 1)
        if not Station.objects.filter(hardware_number=number).exists():
            return number
    raise RuntimeError('Could not allocate a unique synthetic hardware_number')


class StationMeasure(models.Model):
    station = models.ForeignKey(Station, on_delete=models.CASCADE, null=False, db_index=True)
    features = models.JSONField(null=False, blank=False)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)

class PositionLog(models.Model):
    message_id = models.BigIntegerField(db_index=True, null=True)
    station = models.ForeignKey(Station, on_delete=models.CASCADE, db_index=True)
    campus = models.ForeignKey('Campus', on_delete=models.SET_NULL, null=True, blank=True, db_index=True)
    latitude = models.FloatField(db_index=True)
    longitude = models.FloatField(db_index=True)
    altitude = models.FloatField(null=True)
    ground_speed = models.FloatField(null=True)
    ground_track = models.FloatField(null=True)
    timestamp = models.DateTimeField(null=True, db_index=True)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)
    updated_on = models.DateField(null=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['station', '-updated_at'], name='poslog_station_updated_at'),
        ]

class AircraftPositionLog(models.Model):
    message_id = models.BigIntegerField(db_index=True, null=True)
    aircraft = models.ForeignKey('Aircraft', on_delete=models.CASCADE, db_index=True)
    campus = models.ForeignKey('Campus', on_delete=models.SET_NULL, null=True, blank=True, db_index=True)
    latitude = models.FloatField(db_index=True)
    longitude = models.FloatField(db_index=True)
    altitude = models.FloatField(null=True)
    ground_speed = models.FloatField(null=True)
    ground_track = models.FloatField(null=True)
    timestamp = models.DateTimeField(null=True, db_index=True)
    timestamp_minute = models.DateTimeField(null=True, db_index=True)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)
    updated_on = models.DateField(null=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['aircraft', 'latitude', 'longitude', 'timestamp_minute'],
                name='unique_aircraftpositionlog_aircraft_lat_lon_minute',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.timestamp is not None:
            ts = self.timestamp
            if timezone.is_naive(ts):
                ts = timezone.make_aware(ts, datetime_timezone.utc)
            self.timestamp_minute = ts.replace(second=0, microsecond=0)
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and self.timestamp is not None:
            u = list(update_fields)
            if 'timestamp_minute' not in u:
                u.append('timestamp_minute')
            kwargs['update_fields'] = u
        super().save(*args, **kwargs)

class TelemetryLog(models.Model):
    message_id = models.BigIntegerField(db_index=True, null=True, unique=True)
    station = models.ForeignKey(Station, on_delete=models.CASCADE, db_index=True)
    position_log = models.ForeignKey(PositionLog, on_delete=models.CASCADE, null=True, db_index=True)
    temperature = models.FloatField(null=True)
    relative_humidity = models.FloatField(null=True)
    barometric_pressure = models.FloatField(null=True)
    wind_direction = models.FloatField(null=True)
    wind_speed = models.FloatField(null=True)
    wind_gust = models.FloatField(null=True)
    wind_lull = models.FloatField(null=True)
    current = models.FloatField(null=True)
    voltage = models.FloatField(null=True)
    battery_level = models.FloatField(null=True)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)
    updated_on = models.DateField(null=True, db_index=True)

class TextLog(models.Model):
    station = models.ForeignKey(Station, on_delete=models.CASCADE, db_index=True)
    position_log = models.ForeignKey(PositionLog, on_delete=models.RESTRICT, null=True, db_index=True)
    destination = models.ForeignKey(Station, related_name='destination', on_delete=models.SET_NULL, db_index=True, null=True, blank=True)
    text = models.TextField(db_index=True)
    serial_number = models.BigIntegerField(db_index=True, unique=True)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)
    updated_on = models.DateField(null=True, db_index=True)
    def serialize(self, show_all=False):
        station_type = self.station.station_type
        if station_type == 'ignore' and show_all: station_type = 'infrastructure'
        
        # Use position_log timestamp if available (for planned locations), otherwise use updated_at
        timestamp = self.updated_at
        if self.position_log and self.position_log.timestamp:
            timestamp = self.position_log.timestamp
            
        return {
            "id": self.id,
            "stataion_id": self.station_id,
            "station": self.station.name,
            "station_type": station_type,
            "text": self.text,
            "position": [getattr(self.position_log, 'latitude', None),getattr(self.position_log, 'longitude', None)],
            "updated_at": timestamp
        }

class NeighborLog(models.Model):
    station = models.ForeignKey(Station, on_delete=models.CASCADE, db_index=True)
    neighbor = models.ForeignKey(Station, related_name='neighbor', on_delete=models.CASCADE, db_index=True)
    position_log = models.ForeignKey(PositionLog, on_delete=models.CASCADE, null=True, db_index=True)
    rssi = models.FloatField()
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)

class Geofence(models.Model):
    latitude1 = models.FloatField()
    longitude1 = models.FloatField()
    latitude2 = models.FloatField()
    longitude2 = models.FloatField()
    def outside(self, lat, lon):
        return lat < self.latitude1 or lat > self.latitude2 or lon < self.longitude1 or lon > self.longitude2

    def as_bootstrap(self):
        return {
            'latitude1': self.latitude1,
            'longitude1': self.longitude1,
            'latitude2': self.latitude2,
            'longitude2': self.longitude2,
        }

class UserProfile(models.Model):
    """One-to-one extension of User; use for app-specific user data (e.g. campus)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile', db_index=True)
    campus = models.ForeignKey('Campus', on_delete=models.SET_NULL, null=True, blank=True, db_index=True)
    map_station = models.ForeignKey(
        'Station',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='owned_by_profiles',
        db_index=True,
    )


class Campus(models.Model):
    name = models.CharField(max_length=64, db_index=True, null=False)
    latitude = models.FloatField()
    longitude = models.FloatField()
    altitude = models.FloatField(null=True, blank=True)
    mailing_address = models.TextField(null=True, blank=True)
    inner_geofence = models.ForeignKey(Geofence, related_name='inner_campus_set', on_delete=models.SET_NULL, null=True, db_index=True, blank=True)
    outer_geofence = models.ForeignKey(Geofence, related_name='outer_campus_set', on_delete=models.SET_NULL, null=True, db_index=True, blank=True)
    time_zone = models.TextField(null=False, default='America/Denver')
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)

    def __str__(self):
        return self.name

    def as_bootstrap(self):
        return {
            'name': self.name,
            'latitude': self.latitude,
            'longitude': self.longitude,
            'altitude': self.altitude,
            'mailing_address': self.mailing_address or '',
            'inner_geofence': self.inner_geofence.as_bootstrap() if self.inner_geofence_id else None,
            'outer_geofence': self.outer_geofence.as_bootstrap() if self.outer_geofence_id else None,
            'time_zone': self.time_zone,
            'updated_at': self.updated_at.isoformat() if self.updated_at else '',
        }


class Export(models.Model):
    """Token that lets a client bootstrap a campus for one user."""
    uuid = models.UUIDField(default=uuid.uuid4, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_index=True)
    campus = models.ForeignKey(Campus, on_delete=models.CASCADE, db_index=True)
    start_date = models.DateField(
        null=True,
        blank=True,
        help_text='When set, the oldest date allowed for log export.',
    )
    end_date = models.DateField(
        null=True,
        blank=True,
        help_text='When set, the newest date allowed for log export.',
    )

    def as_bootstrap(self):
        user = self.user
        return {
            'user': {
                'name': user.get_full_name(),
                'email': user.email,
                'logname': user.username,
            },
            'campus': self.campus.as_bootstrap(),
        }


class Vehicle(models.Model):
    name = models.CharField(max_length=64, db_index=True, null=False)
    campus = models.ForeignKey(Campus, on_delete=models.CASCADE, db_index=True)
    station = models.ForeignKey(Station, on_delete=models.CASCADE, db_index=True)

class Crew(models.Model):
    campus = models.ForeignKey(Campus, on_delete=models.CASCADE, db_index=True)
    name = models.CharField(max_length=64, db_index=True, null=False)
    start_date = models.DateField(null=False)
    end_date = models.DateField(null=False)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)

class Crewmember(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_index=True)
    crew = models.ForeignKey(Crew, on_delete=models.CASCADE, db_index=True)
    role = models.CharField(max_length=64, db_index=True, null=False)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)

class CrewmemberVitals(models.Model):
    crewmember = models.ForeignKey(Crewmember, on_delete=models.CASCADE, db_index=True)
    vitals = models.JSONField(null=False, blank=False)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)

class Eva(models.Model):
    name = models.CharField(max_length=64, db_index=True, null=False)
    crew = models.ForeignKey(Crew, on_delete=models.CASCADE, db_index=True)
    start_at = models.DateTimeField(null=False, db_index=True)
    end_at = models.DateTimeField(null=False, db_index=True)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)

class EvaCrewmember(models.Model):
    eva = models.ForeignKey(Eva, on_delete=models.CASCADE, db_index=True)
    crewmember = models.ForeignKey(Crewmember, on_delete=models.CASCADE, db_index=True)

class EvaVehicle(models.Model):
    eva = models.ForeignKey(Eva, on_delete=models.CASCADE, db_index=True)
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, db_index=True)

class EvaStation(models.Model):
    eva = models.ForeignKey(Eva, on_delete=models.CASCADE, db_index=True)
    station = models.ForeignKey(Station, on_delete=models.CASCADE, db_index=True)
    eva_vehicle = models.ForeignKey(EvaVehicle, on_delete=models.SET_NULL, null=True)
    eva_crewmember = models.ForeignKey(EvaCrewmember, on_delete=models.SET_NULL, null=True)

class Aircraft(models.Model):
    hex = models.CharField(max_length=255, db_index=True, unique=True)
    campus = models.ForeignKey(Campus, on_delete=models.CASCADE, db_index=True)
    features = models.JSONField(null=True, blank=True)
    updated_at = models.DateTimeField(null=False, db_index=True, auto_now=True)
    updated_on = models.DateField(null=True, db_index=True)


class APRSPosition(models.Model):
    """Cache of last-seen APRS positions from the background feed (run_aprs_feed)."""
    callsign = models.CharField(max_length=32, db_index=True, unique=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    altitude = models.FloatField(null=True, blank=True)
    symbol = models.CharField(max_length=16, null=True, blank=True)
    comment = models.TextField(null=True, blank=True)
    path = models.TextField(null=True, blank=True)
    course = models.FloatField(null=True, blank=True)
    speed = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(null=False, db_index=True)
