import uuid

from django import forms
from django.contrib import admin
from django.contrib.auth.models import User

from .models import *

class HardwareAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Hardware._meta.fields]
class StationAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Station._meta.fields]
    exclude = ('last_position',)
class StationProfileAdmin(admin.ModelAdmin):
    list_display = [f.name for f in StationProfile._meta.fields]
class PositionLogAdmin(admin.ModelAdmin):
    list_display = [f.name for f in PositionLog._meta.fields]
    readonly_fields = ('updated_at',)
class TelemetryLogAdmin(admin.ModelAdmin):
    list_display = [f.name for f in TelemetryLog._meta.fields]
    exclude = ('position_log',)
class TextLogAdmin(admin.ModelAdmin):
    list_display = [f.name for f in TextLog._meta.fields]
    exclude = ('position_log','destination',)
class NeighborLogAdmin(admin.ModelAdmin):
    list_display = [f.name for f in NeighborLog._meta.fields]
class StationMeasureAdmin(admin.ModelAdmin):
    list_display = [f.name for f in StationMeasure._meta.fields]

class CampusAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Campus._meta.fields]

class ExportAdminForm(forms.ModelForm):
    class Meta:
        model = Export
        fields = ('uuid', 'user', 'campus', 'start_date', 'end_date')
        widgets = {
            'uuid': forms.TextInput(attrs={'readonly': 'readonly', 'size': 36}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound and not self.instance.pk:
            generated = self.instance.uuid or uuid.uuid4()
            self.instance.uuid = generated
            self.initial['uuid'] = generated


class ExportAdmin(admin.ModelAdmin):
    form = ExportAdminForm
    list_display = [f.name for f in Export._meta.fields]
    fields = ('uuid', 'user', 'campus', 'start_date', 'end_date')

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'user':
            kwargs['queryset'] = User.objects.order_by('username')
            # Admin CSS sets select { height: 1.875rem }, which collapses a
            # scrolling list to one line. 18.75rem is about ten times that.
            kwargs['widget'] = forms.Select(attrs={'size': 20, 'style': 'height: 18.75rem;'})
        elif db_field.name == 'campus':
            kwargs['queryset'] = Campus.objects.order_by('name')
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

class VehicleAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Vehicle._meta.fields]

class CrewAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Crew._meta.fields]

class CrewmemberAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Crewmember._meta.fields]

class EvaAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Eva._meta.fields]

class EvaCrewmemberAdmin(admin.ModelAdmin):
    list_display = [f.name for f in EvaCrewmember._meta.fields]

class EvaVehicleAdmin(admin.ModelAdmin):
    list_display = [f.name for f in EvaVehicle._meta.fields]

class EvaStationAdmin(admin.ModelAdmin):
    list_display = [f.name for f in EvaStation._meta.fields]

class GeofenceAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Geofence._meta.fields]

class AircraftAdmin(admin.ModelAdmin):
    list_display = [f.name for f in Aircraft._meta.fields]

class AircraftPositionLogAdmin(admin.ModelAdmin):
    list_display = [f.name for f in AircraftPositionLog._meta.fields]

class APRSPositionAdmin(admin.ModelAdmin):
    list_display = [f.name for f in APRSPosition._meta.fields]
    list_filter = ('updated_at',)
    search_fields = ('callsign', 'comment')

admin.site.register(Hardware, HardwareAdmin)
admin.site.register(Station, StationAdmin)
admin.site.register(StationProfile, StationProfileAdmin)
admin.site.register(PositionLog, PositionLogAdmin)
admin.site.register(TelemetryLog, TelemetryLogAdmin)
admin.site.register(TextLog, TextLogAdmin)
admin.site.register(NeighborLog, NeighborLogAdmin)
admin.site.register(StationMeasure, StationMeasureAdmin)
admin.site.register(Campus, CampusAdmin)
admin.site.register(Export, ExportAdmin)
admin.site.register(Vehicle, VehicleAdmin)
admin.site.register(Crew, CrewAdmin)
admin.site.register(Crewmember, CrewmemberAdmin)
admin.site.register(Eva, EvaAdmin)
admin.site.register(EvaCrewmember, EvaCrewmemberAdmin)
admin.site.register(EvaVehicle, EvaVehicleAdmin)
admin.site.register(EvaStation, EvaStationAdmin)
admin.site.register(Geofence, GeofenceAdmin)
admin.site.register(Aircraft, AircraftAdmin)
admin.site.register(AircraftPositionLog, AircraftPositionLogAdmin)
admin.site.register(APRSPosition, APRSPositionAdmin)
