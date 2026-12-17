from datetime import timezone as dt_utc
from zoneinfo import ZoneInfo

from django.contrib import admin
from import_export import resources
from import_export.admin import ImportExportModelAdmin

from .models import HydroStation, HydroReading

_LIMA_TZ = ZoneInfo('America/Lima')

def _fmt_lima(dt):
    """Formatea datetime naive (asumido UTC) o aware a hora Lima."""
    if dt is None:
        return '—'
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_utc.utc)
    return dt.astimezone(_LIMA_TZ).strftime('%d-%m-%Y %H:%M:%S')


# =================== Hydro Station =====================
class HydroStationResource(resources.ModelResource):
    class Meta:
        model = HydroStation


@admin.register(HydroStation)
class HydroStationAdmin(ImportExportModelAdmin):
    resource_class = HydroStationResource

    def DateCreatedFormat(self, obj):
        return _fmt_lima(obj.DateCreate)
    DateCreatedFormat.admin_order_field = 'DateCreate'
    DateCreatedFormat.short_description = 'Date Create'

    list_display = (
        'id',
        'StationName',
        'Owner',
        'WaterBodyType',
        'WaterBodyName',
        'MacAddress',
        'SimPhone',
        'LevelTare',
        'Latitude',
        'Longitude',
        'Altitude',
        'LevelWarning',
        'LevelCritical',
        'Status',
        'DateCreatedFormat',
    )
    search_fields = ('StationName', 'Description', 'WaterBodyName', 'MacAddress', 'SimPhone')
    readonly_fields = ('RainResetId', 'RainResetSentAt')
    list_filter = ('Status', 'WaterBodyType', 'HasWaterLevel', 'HasWaterPH', 'HasWaterTemp')
    fieldsets = (
        ('General', {'fields': ('Owner', 'StationName', 'Description', 'Status')}),
        ('Ubicación', {'fields': ('Latitude', 'Longitude', 'Altitude',
                                  'WaterBodyType', 'WaterBodyName')}),
        ('Tara y umbrales de nivel', {
            'fields': ('LevelTare', 'LevelWarning', 'LevelCritical'),
            'description': 'Altura del flujo = tara − distancia medida por el sensor (montado arriba).',
        }),
        ('Dispositivo', {'fields': ('MacAddress', 'SimPhone', 'TimeSleep')}),
        ('Pluviómetro', {'fields': ('RainMmPerTip', 'RainResetPending', 'RainResetId', 'RainResetSentAt'),
                         'description': 'Precipitación = vaciadas × mm por vaciada. "Reiniciar contador": '
                                        'se envía resetRain al equipo en su próximo mensaje y luego se desactiva.'}),
        ('Sensores', {'fields': ('HasTempHumidity', 'HasSolarRadiation', 'HasPrecipitation',
                                 'HasWindSpeed', 'HasWindDirection', 'HasWaterLevel', 'HasWaterPH', 'HasWaterTemp')}),
    )


# =================== Hydro Reading =====================
class HydroReadingResource(resources.ModelResource):
    class Meta:
        model = HydroReading


@admin.register(HydroReading)
class HydroReadingAdmin(ImportExportModelAdmin):
    resource_class = HydroReadingResource

    @admin.display(description='Fecha servidor (Lima)', ordering='DateCreate')
    def DateCreateLima(self, obj):
        return _fmt_lima(obj.DateCreate)

    @admin.display(description='Fecha dispositivo (Lima)', ordering='LocalTimestamp')
    def LocalTimestampLima(self, obj):
        return _fmt_lima(obj.LocalTimestamp)

    list_display = (
        'id',
        'Station',
        'DateCreateLima',
        'LocalTimestampLima',
        'Temperature',
        'Humidity',
        'WindDirection',
        'WindSpeed',
        'RainTips',
        'RainTipsInterval',
        'Precipitation',
        'SolarRadiation',
        'RawDistance',
        'WaterLevel',
        'WaterPH',
        'WaterTemperature',
        'VoltageBattery',
    )
    search_fields = ('Station__StationName',)
    list_filter = ('Station', 'DateCreate')
    date_hierarchy = 'DateCreate'
    list_select_related = ('Station',)
