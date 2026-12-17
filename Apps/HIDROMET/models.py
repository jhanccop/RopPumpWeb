from django.core.validators import RegexValidator
from django.db import models
from django.conf import settings

def rain_interval(counter, previous_counter):
    """Vaciadas del intervalo a partir del contador acumulado RA del equipo.

    = RA actual − RA de la lectura anterior. Si el contador bajó, el equipo se reinició:
    las vaciadas desde el reinicio son el valor actual. Sin lectura anterior → None.
    """
    if counter is None or previous_counter is None:
        return None
    return counter - previous_counter if counter >= previous_counter else counter


from .managers import HydroStationManager, HydroReadingManager


class HydroStation(models.Model):
    id = models.BigAutoField(primary_key=True)

    Owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='hm_owner'
    )
    DateCreate = models.DateTimeField(auto_now_add=True)

    StationName = models.CharField('Nombre de estación', max_length=100, unique=True)
    Description = models.TextField('Descripción', max_length=500, blank=True, null=True)

    # Location
    Latitude = models.FloatField('Latitud', null=True, blank=True)
    Longitude = models.FloatField('Longitud', null=True, blank=True)
    Altitude = models.FloatField('Altitud (m.s.n.m.)', null=True, blank=True)

    # Monitored water body
    WATERBODY_CHOICES = (
        ('Rio',      'Río'),
        ('Cuenca',   'Cuenca'),
        ('Quebrada', 'Quebrada'),
        ('Laguna',   'Laguna / Lago'),
        ('Canal',    'Canal'),
        ('Otro',     'Otro'),
    )
    WaterBodyType = models.CharField('Tipo de cuerpo de agua', max_length=10,
                                     choices=WATERBODY_CHOICES, default='Rio')
    WaterBodyName = models.CharField('Nombre del cuerpo de agua', max_length=100,
                                     blank=True, null=True)

    # Water level reference: el sensor mide la distancia desde arriba hasta la superficie del agua
    LevelTare = models.FloatField(
        'Tara de altura (m)', null=True, blank=True,
        help_text='Distancia del sensor al fondo del cauce. Altura del flujo = tara − distancia medida.'
    )

    # Water level thresholds (m)
    LevelWarning = models.FloatField('Nivel de alerta (m)', null=True, blank=True)
    LevelCritical = models.FloatField('Nivel crítico (m)', null=True, blank=True)


    # Available sensors
    HasTempHumidity = models.BooleanField('Sensor Temperatura y Humedad', default=True)
    HasSolarRadiation = models.BooleanField('Sensor Radiación Solar', default=False)
    HasPrecipitation = models.BooleanField('Sensor Precipitación', default=False)
    # Pluviómetro de cubeta basculante: Ø colector 130 mm, 4.3 ml por vaciada → 4.3 / (π·65²/1000) ≈ 0.324 mm
    RainMmPerTip = models.FloatField(
        'Precipitación por vaciada (mm)', default=0.324,
        help_text='Lámina de agua equivalente a una vaciada del pluviómetro. Precipitación = vaciadas × este valor.'
    )
    # Reinicio del contador de vaciadas: acción pendiente que el cliente MQTT envía (resetRain)
    # en la respuesta de configuración al próximo mensaje del equipo, y luego desactiva.
    RainResetPending = models.BooleanField(
        'Reiniciar contador de vaciadas', default=False,
        help_text='Se envía al equipo en su próximo mensaje y luego se desactiva sola.'
    )
    RainResetId = models.CharField('Identificador de reinicio', max_length=20, blank=True, null=True,
                                   help_text='Valor de resetRain: AAAA-MM-DD-NN (fecha Lima y número del día).')
    RainResetSentAt = models.DateTimeField('Reinicio enviado', null=True, blank=True)
    HasWindSpeed = models.BooleanField('Sensor Velocidad de Viento', default=False)
    HasWindDirection = models.BooleanField('Sensor Dirección de Viento', default=False)
    HasWaterLevel = models.BooleanField('Sensor Nivel de Agua', default=True)
    HasWaterPH = models.BooleanField('Sensor pH de Agua', default=False)
    HasWaterTemp = models.BooleanField('Sensor Temperatura de Agua', default=False)

    MacAddress = models.CharField('MAC Address', max_length=17, blank=True, null=True,
                                  help_text='e.g. AA:BB:CC:DD:EE:FF')
    SimPhone = models.CharField(
        'N° celular del chip', max_length=20, blank=True, null=True,
        validators=[RegexValidator(r'^\+?[0-9 ()-]{6,19}$',
                                   'Ingresa un número válido, p. ej. +51 987 654 321.')],
        help_text='Opcional. Solo si la estación se comunica por chip celular (GSM/LTE).'
    )

    SLEEP_CHOICES = (
        ('5m',  'Cada 5 minutos'),
        ('15m', 'Cada 15 minutos'),
        ('30m', 'Cada 30 minutos'),
        ('1h',  'Cada 1 hora'),
    )
    TimeSleep = models.CharField('Intervalo de lectura', max_length=3,
                                 choices=SLEEP_CHOICES, default='15m')

    STATUS_CHOICES = (
        ('Active', 'Activa'),
        ('Inactive', 'Inactiva'),
        ('Maintenance', 'Mantenimiento'),
        ('Out of service', 'Fuera de servicio'),
    )
    Status = models.CharField('Estado', max_length=50, choices=STATUS_CHOICES, default='Active')

    objects = HydroStationManager()

    class Meta:
        verbose_name = 'Estación Hidrometeorológica'
        verbose_name_plural = 'Estaciones Hidrometeorológicas'

    def __str__(self):
        return self.StationName

    def save(self, *args, **kwargs):
        # Al activar el reinicio se genera un identificador nuevo (fecha Lima + número del día)
        if self.RainResetPending:
            was_pending = bool(self.pk and HydroStation.objects.filter(pk=self.pk, RainResetPending=True).exists())
            if not was_pending:
                self.RainResetId = self.next_rain_reset_id()
                self.RainResetSentAt = None
        super().save(*args, **kwargs)

    def next_rain_reset_id(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo('America/Lima')).strftime('%Y-%m-%d')
        seq = 1
        if self.RainResetId and self.RainResetId.startswith(today + '-'):
            try:
                seq = int(self.RainResetId.rsplit('-', 1)[1]) + 1
            except ValueError:
                seq = 1
        return f'{today}-{seq:02d}'

    def rain_mm(self, tips):
        """Precipitación (mm) a partir del número de vaciadas del pluviómetro."""
        if tips is None:
            return None
        return round(tips * self.RainMmPerTip, 3)

    def flow_height(self, raw_distance):
        """Altura del flujo a partir de la distancia medida por el sensor (desde arriba)."""
        if raw_distance is None or self.LevelTare is None:
            return None
        return round(self.LevelTare - raw_distance, 4)

    def level_state(self, level):
        """Clasifica un nivel de agua frente a los umbrales: normal | warning | critical."""
        if level is None:
            return None
        if self.LevelCritical is not None and level >= self.LevelCritical:
            return 'critical'
        if self.LevelWarning is not None and level >= self.LevelWarning:
            return 'warning'
        return 'normal'



class HydroReading(models.Model):
    id = models.BigAutoField(primary_key=True)

    Station = models.ForeignKey(
        HydroStation,
        on_delete=models.CASCADE,
        related_name='readings'
    )
    DateCreate      = models.DateTimeField('Fecha servidor', auto_now_add=False, auto_now=False)
    LocalTimestamp  = models.DateTimeField('Fecha dispositivo', null=True, blank=True)
    TypeConn        = models.CharField('Tipo de conexión', max_length=10, null=True, blank=True)

    # Meteorological variables
    Temperature = models.FloatField('Temperatura ambiente (°C)', null=True, blank=True)
    Humidity = models.FloatField('Humedad (%)', null=True, blank=True)
    WindDirection = models.FloatField('Dirección del viento (°)', null=True, blank=True)
    WindSpeed = models.FloatField('Velocidad del viento (m/s)', null=True, blank=True)
    RainTips = models.IntegerField('Contador de vaciadas (RA)', null=True, blank=True,
                                   help_text='Contador acumulado de vaciadas enviado por el equipo (campo RA).')
    RainTipsInterval = models.IntegerField('Vaciadas en el intervalo (n)', null=True, blank=True,
                                           help_text='RA actual − RA de la lectura anterior de la estación.')
    Precipitation = models.FloatField('Precipitación (mm)', null=True, blank=True,
                                      help_text='Calculada: vaciadas del intervalo × mm por vaciada de la estación.')
    SolarRadiation = models.FloatField('Radiación solar (W/m²)', null=True, blank=True)

    # Hydrological variables
    RawDistance = models.FloatField('Distancia medida (m)', null=True, blank=True,
                                    help_text='Lectura del sensor: distancia desde arriba hasta la superficie del agua.')
    WaterLevel = models.FloatField('Altura del flujo (m)', null=True, blank=True)
    WaterPH = models.FloatField('pH del agua', null=True, blank=True)
    WaterTemperature = models.FloatField('Temperatura del agua (°C)', null=True, blank=True)

    VoltageBattery = models.FloatField('Voltaje batería (V)', null=True, blank=True)

    objects = HydroReadingManager()

    class Meta:
        verbose_name = 'Lectura Hidrometeorológica'
        verbose_name_plural = 'Lecturas Hidrometeorológicas'
        ordering = ['-DateCreate']

    def __str__(self):
        return f'{self.Station} - {self.DateCreate}'

    def save(self, *args, **kwargs):
        # La altura del flujo se deriva de la distancia medida y la tara vigente de la estación
        if self.RawDistance is not None and self.Station.LevelTare is not None:
            self.WaterLevel = self.Station.flow_height(self.RawDistance)
        # Precipitación: diferencia del contador RA con la lectura anterior de la estación
        if self.RainTips is not None:
            prev = self.previous_rain_reading()
            self.RainTipsInterval = rain_interval(self.RainTips, prev.RainTips if prev else None)
            self.Precipitation = self.Station.rain_mm(self.RainTipsInterval)
        super().save(*args, **kwargs)

    def _rain_ts(self):
        return self.LocalTimestamp or self.DateCreate

    def previous_rain_reading(self):
        """Lectura anterior de la estación (por hora del dispositivo) que tenga contador RA."""
        from django.db.models import F
        from django.db.models.functions import Coalesce
        qs = (HydroReading.objects.filter(Station_id=self.Station_id, RainTips__isnull=False)
              .annotate(ts=Coalesce(F('LocalTimestamp'), F('DateCreate')))
              .filter(ts__lt=self._rain_ts()))
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        return qs.order_by('-ts', '-id').first()

    @property
    def level_state(self):
        return self.Station.level_state(self.WaterLevel)
