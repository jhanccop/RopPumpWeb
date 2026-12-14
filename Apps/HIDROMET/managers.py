from datetime import datetime, time, timedelta, timezone as dt_utc
from zoneinfo import ZoneInfo

from django.db import models
from django.db.models import Max

_LIMA_TZ = ZoneInfo('America/Lima')


def lima_day_bounds(date_from, date_to):
    """Fechas Lima [date_from, date_to] → límites naive UTC [inicio, fin) (DateCreate se guarda en UTC)."""
    def to_utc(d):
        return datetime.combine(d, time.min, _LIMA_TZ).astimezone(dt_utc.utc).replace(tzinfo=None)
    return to_utc(date_from), to_utc(date_to + timedelta(days=1))


# Variables registradas por cada lectura (orden usado en reportes y CSV)
READING_FIELDS = (
    'Temperature', 'Humidity',
    'WindDirection', 'WindSpeed',
    'RainTips', 'RainTipsInterval', 'Precipitation', 'SolarRadiation',
    'RawDistance', 'WaterLevel', 'WaterPH', 'WaterTemperature',
)


_STATION_LIST_FIELDS = (
    'id', 'StationName', 'Description', 'MacAddress',
    'Latitude', 'Longitude', 'Altitude',
    'WaterBodyType', 'WaterBodyName',
    'LevelTare', 'LevelWarning', 'LevelCritical',
    'Status',
    'HasTempHumidity', 'HasSolarRadiation', 'HasPrecipitation', 'HasWindSpeed', 'HasWindDirection',
    'HasWaterLevel', 'HasWaterPH', 'HasWaterTemp',
    'Owner__CompanyId__CompanyName',
)


class HydroStationManager(models.Manager):

    def for_user(self, user):
        """Estaciones visibles para el usuario: superadmin → todas; resto → las de su compañía."""
        if user.is_superadmin:
            return self.all()
        return self.filter(Owner__CompanyId=user.CompanyId_id) if user.CompanyId_id else self.none()

    def list_for_user(self, user):
        return self.for_user(user).values(*_STATION_LIST_FIELDS).order_by('StationName')

    def get_by_company(self, company_name):
        return self.filter(
            Owner__CompanyId__CompanyName=company_name
        )

    def list_by_company(self, company_name):
        return self.filter(
            Owner__CompanyId__CompanyName=company_name
        ).values(
            'id', 'StationName', 'Description', 'MacAddress',
            'Latitude', 'Longitude', 'Altitude',
            'WaterBodyType', 'WaterBodyName',
            'LevelTare', 'LevelWarning', 'LevelCritical',
            'Status',
            'HasTempHumidity', 'HasSolarRadiation', 'HasPrecipitation', 'HasWindSpeed', 'HasWindDirection',
            'HasWaterLevel', 'HasWaterPH', 'HasWaterTemp',
        )


class HydroReadingManager(models.Manager):

    def get_by_station(self, station_id):
        return self.filter(Station__id=station_id).order_by('-DateCreate')

    def get_latest_by_station(self, station_id):
        return self.filter(Station__id=station_id).order_by('-DateCreate').first()

    def get_range_by_station(self, station_id, date_from, date_to):
        start, end = lima_day_bounds(date_from, date_to)
        return self.filter(
            Station__id=station_id,
            DateCreate__gte=start,
            DateCreate__lt=end,
        ).order_by('-DateCreate')

    def for_user(self, user):
        from .models import HydroStation
        return self.filter(Station__in=HydroStation.objects.for_user(user))

    def get_range_for_user(self, user, date_from, date_to):
        start, end = lima_day_bounds(date_from, date_to)
        return self.for_user(user).filter(
            DateCreate__gte=start,
            DateCreate__lt=end,
        ).values(
            'id', 'Station__StationName', 'DateCreate', *READING_FIELDS,
        ).order_by('Station__StationName', 'DateCreate')

    def get_range_by_company(self, company_name, date_from, date_to):
        start, end = lima_day_bounds(date_from, date_to)
        return self.filter(
            Station__Owner__CompanyId__CompanyName=company_name,
            DateCreate__gte=start,
            DateCreate__lt=end,
        ).values(
            'id', 'Station__StationName', 'DateCreate', *READING_FIELDS,
        ).order_by('Station__StationName', 'DateCreate')

    def get_latest_per_station(self, company_name=None, stations=None):
        """Última lectura de cada estación (de un queryset de estaciones, de una compañía, o de todas las activas)."""
        qs = self.all()
        if stations is not None:
            qs = qs.filter(Station__in=stations)
        elif company_name:
            qs = qs.filter(Station__Owner__CompanyId__CompanyName=company_name)
        else:
            qs = qs.filter(Station__Status='Active')
        latest_ids = (
            qs.values('Station')
            .annotate(last_id=Max('id'))
            .values('last_id')
        )
        return self.filter(id__in=latest_ids).select_related('Station').order_by('Station__StationName')
