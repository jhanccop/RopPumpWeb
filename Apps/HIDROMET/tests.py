import json
from datetime import datetime, timedelta

from django.test import TestCase
from django.urls import reverse

from Apps.company.models import Company
from Apps.users.models import User, Application
from .models import HydroStation, HydroReading


class HidrometViewsTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        company = Company.objects.create(CompanyName='HydroCo', LocationState='Cusco', LocationCounty='Urubamba')
        other = Company.objects.create(CompanyName='OtherCo', LocationState='Lima', LocationCounty='Lima')

        cls.user = User.objects.create_user('hm_admin', 'hm@test.com', 'pass1234',
                                            CompanyId=company, Role='admin')
        cls.user.Applications.add(Application.objects.get(Code='hidromet'))
        cls.no_access = User.objects.create_user('no_hm', 'no@test.com', 'pass1234', CompanyId=company)
        cls.outsider = User.objects.create_user('out', 'out@test.com', 'pass1234', CompanyId=other)

        cls.station = HydroStation.objects.create(
            Owner=cls.user, StationName='Rio Vilcanota', WaterBodyName='Vilcanota',
            Latitude=-13.3, Longitude=-72.1, LevelWarning=1.5, LevelCritical=2.0,
            MacAddress='AA:BB:CC:DD:EE:FF', HasWaterPH=True, HasWaterTemp=True,
            HasWindSpeed=True, HasWindDirection=True, HasPrecipitation=True, HasSolarRadiation=True,
        )
        cls.foreign_station = HydroStation.objects.create(Owner=cls.outsider, StationName='Ajena')
        now = datetime.utcnow()
        for i, level in enumerate((1.2, 1.7, 2.3)):
            HydroReading.objects.create(
                Station=cls.station, DateCreate=now - timedelta(hours=3 - i), LocalTimestamp=now,
                Temperature=18.5, Humidity=70, WindDirection=200, WindSpeed=3.2,
                Precipitation=0.4, SolarRadiation=500, WaterLevel=level, WaterPH=7.4,
                WaterTemperature=12.1, VoltageBattery=3.9,
            )

    def setUp(self):
        self.client.force_login(self.user)

    def test_application_registered(self):
        app = Application.objects.get(Code='hidromet')
        self.assertEqual(app.DashboardUrl, '/hidromet/')

    def test_level_state(self):
        self.assertEqual(self.station.level_state(1.0), 'normal')
        self.assertEqual(self.station.level_state(1.6), 'warning')
        self.assertEqual(self.station.level_state(2.0), 'critical')
        self.assertIsNone(self.station.level_state(None))

    def test_private_pages_render(self):
        pk = self.station.pk
        for name, args in (
            ('dashboard', []), ('station_list', []), ('station_add', []),
            ('station_update', [pk]), ('station_remove', [pk]), ('station_detail', [pk]),
            ('reading_list', []), ('reading_add', []), ('report', []),
        ):
            with self.subTest(name=name):
                resp = self.client.get(reverse(f'hidromet:{name}', args=args))
                self.assertEqual(resp.status_code, 200)
        resp = self.client.get(reverse('hidromet:dashboard'))
        self.assertEqual(resp.context['level_alerts'], 1)
        self.assertContains(resp, 'Rio Vilcanota')

    def _chart_json(self, resp):
        html = resp.content.decode()
        start = html.index('<script id="hm-data" type="application/json">') + len('<script id="hm-data" type="application/json">')
        return json.loads(html[start:html.index('</script>', start)])

    def test_chart_json_is_valid(self):
        data = self._chart_json(self.client.get(reverse('hidromet:station_detail', args=[self.station.pk])))
        self.assertEqual(data['level'], [1.2, 1.7, 2.3])
        self.assertEqual(data['critical'], 2.0)

        self.station.LevelWarning = self.station.LevelCritical = None
        self.station.save()
        self.client.logout()
        data = self._chart_json(self.client.get(reverse('hidromet:public_detail', args=[self.station.pk])))
        self.assertIsNone(data['warning'])
        self.assertEqual(len(data['dates']), 3)

    def test_river_animation(self):
        resp = self.client.get(reverse('hidromet:station_detail', args=[self.station.pk]))
        self.assertContains(resp, 'id="hm-river"')
        self.assertContains(resp, 'data-level="2.300000"')
        self.assertContains(resp, 'data-critical="2.000000"')

        self.assertContains(resp, 'data-has-ws="1"')
        self.assertContains(resp, 'data-has-wd="1"')
        self.assertContains(resp, 'data-ws="3.200000"')

        # Sin sensor de nivel la escena se muestra igual, con el resto de sensores
        self.station.HasWaterLevel = False
        self.station.HasWindSpeed = False
        self.station.save()
        resp = self.client.get(reverse('hidromet:station_detail', args=[self.station.pk]))
        self.assertContains(resp, 'id="hm-river"')
        self.assertContains(resp, 'data-has-level="0"')
        self.assertContains(resp, 'data-has-ws="0"')
        self.assertContains(resp, 'data-has-wd="1"')

    def test_detail_table_only_enabled_sensors(self):
        url = reverse('hidromet:station_detail', args=[self.station.pk])

        def table(resp):
            html = resp.content.decode()
            html = html[html.index('id="readings-table"'):]
            return html[:html.index('</table>')]

        t = table(self.client.get(url))
        self.assertIn('Prec mm', t)
        self.assertEqual(t.count('<th '), 14)

        self.station.HasWindSpeed = self.station.HasWindDirection = self.station.HasPrecipitation = self.station.HasWaterPH = False
        self.station.save()
        t = table(self.client.get(url))
        for label in ('Viento m/s', 'Prec mm', '>pH<'):
            self.assertNotIn(label, t)
        head, body = t.split('<tbody>')
        self.assertEqual(head.count('<th '), 8)
        first_row = body[:body.index('</tr>')]
        self.assertEqual(first_row.count('<td '), 8)

    def test_tare_flow_height(self):
        self.station.LevelTare = 3.0
        self.station.save()
        r = HydroReading.objects.create(Station=self.station, DateCreate=datetime.utcnow(), RawDistance=1.25)
        self.assertAlmostEqual(r.WaterLevel, 1.75)
        self.assertEqual(self.station.flow_height(None), None)

        resp = self.client.get(reverse('hidromet:station_detail', args=[self.station.pk]))
        self.assertContains(resp, 'data-tare="3.000000"')
        self.assertContains(resp, 'data-raw="1.250000"')
        self.assertContains(resp, '3.000 m')
        self.assertNotContains(resp, 'no tiene <strong>tara de altura</strong>')

    def test_missing_tare_warning(self):
        resp = self.client.get(reverse('hidromet:station_detail', args=[self.station.pk]))
        self.assertContains(resp, 'no tiene <strong>tara de altura</strong>')

    def _update_station(self, **extra):
        data = {
            'Owner': self.user.pk, 'StationName': self.station.StationName, 'WaterBodyType': 'Rio',
            'TimeSleep': '15m', 'Status': 'Active', 'HasWaterLevel': 'on',
            'LevelWarning': '1.5', 'LevelCritical': '2.0',
        }
        data.update(extra)
        return self.client.post(reverse('hidromet:station_update', args=[self.station.pk]), data)

    def test_tare_recalc_history(self):
        HydroReading.objects.filter(Station=self.station).update(RawDistance=1.0, WaterLevel=None)

        # Sin marcar "recalcular", el histórico no cambia
        self.assertEqual(self._update_station(LevelTare='2.5').status_code, 302)
        self.assertFalse(HydroReading.objects.filter(Station=self.station, WaterLevel__isnull=False).exists())

        resp = self._update_station(LevelTare='2.5', recalc_history='on')
        self.assertRedirects(resp, reverse('hidromet:station_detail', args=[self.station.pk]),
                             fetch_redirect_response=False)
        levels = set(HydroReading.objects.filter(Station=self.station).values_list('WaterLevel', flat=True))
        self.assertEqual(levels, {1.5})

    def test_tare_validation(self):
        self.assertEqual(self._update_station(LevelTare='-1').status_code, 200)
        self.assertEqual(self._update_station(recalc_history='on').status_code, 200)  # sin tara

    def test_superadmin_sees_all_companies(self):
        # Superadmin de otra compañía (sin la app asignada): ve las estaciones de todas las compañías
        su = User.objects.create_user('boss', 'boss@test.com', 'pass1234', CompanyId=self.outsider.CompanyId)
        su.is_superuser = True
        su.save()
        self.client.force_login(su)
        resp = self.client.get(reverse('hidromet:station_list'))
        self.assertContains(resp, 'Rio Vilcanota')
        self.assertContains(resp, 'HydroCo')
        self.assertContains(resp, 'Ajena')
        self.assertEqual(self.client.get(reverse('hidromet:station_detail', args=[self.station.pk])).status_code, 200)
        resp = self.client.get(reverse('hidromet:dashboard'))
        self.assertEqual(len(resp.context['stations']), 2)
        resp = self.client.get(reverse('hidromet:reading_list'))
        self.assertEqual(len(resp.context['readings']), 3)

        # Un admin normal sigue viendo solo su compañía
        self.client.force_login(self.user)
        resp = self.client.get(reverse('hidromet:station_list'))
        self.assertContains(resp, 'Rio Vilcanota')
        self.assertNotContains(resp, 'Ajena')

    def test_public_detail_hides_sensitive_data(self):
        self.station.LevelTare = 5.432
        self.station.save()
        HydroReading.objects.create(Station=self.station, DateCreate=datetime.utcnow(), RawDistance=1.987,
                                    VoltageBattery=3.777, TypeConn='LTE', Temperature=18.5)
        self.client.logout()
        resp = self.client.get(reverse('hidromet:public_detail', args=[self.station.pk]))
        html = resp.content.decode()
        self.assertContains(resp, 'id="hm-river"')
        self.assertContains(resp, 'data-public="1"')
        for attr in ('data-tare=""', 'data-raw=""', 'data-bat=""'):
            self.assertIn(attr, html)
        # La batería sí se publica (decisión del proyecto); tara, distancia medida y MAC no
        for secret in ('5.432', '1.987', 'AA:BB:CC:DD:EE:FF', 'Distancia medida'):
            self.assertNotIn(secret, html)
        # La vista privada sí conserva esos datos
        self.client.force_login(self.user)
        resp = self.client.get(reverse('hidromet:station_detail', args=[self.station.pk]))
        self.assertContains(resp, 'data-public="0"')
        self.assertContains(resp, 'data-tare="5.432000"')

    def test_wind_compass(self):
        from .templatetags.hidromet_tags import wind_compass
        cases = {0: 'N', 5: 'N', 11.3: 'NNE', 45: 'NE', 90: 'E', 135: 'SE', 180: 'S', 200: 'SSO',
                 225: 'SO', 270: 'O', 311: 'NO', 315: 'NO', 326.3: 'NNO', 350: 'N', 360: 'N'}
        for deg, name in cases.items():
            self.assertEqual(wind_compass(deg), name, deg)
        self.assertIsNone(wind_compass(None))

    def test_disabled_variables_have_no_chart_or_column(self):
        st = HydroStation.objects.create(
            Owner=self.user, StationName='Solo T y viento', HasTempHumidity=True, HasWindSpeed=True,
            HasWindDirection=False, HasPrecipitation=False, HasSolarRadiation=False,
            HasWaterLevel=False, HasWaterPH=False, HasWaterTemp=False,
        )
        HydroReading.objects.create(Station=st, DateCreate=datetime.utcnow(), Temperature=20, Humidity=50,
                                    WindSpeed=2, WindDirection=90, Precipitation=1, SolarRadiation=300)
        # Vista privada: sin gráficos ni columnas de precipitación, radiación ni nivel
        html = self.client.get(reverse('hidromet:station_detail', args=[st.pk])).content.decode()
        for absent in ('id="chart-rain"', 'id="chart-rad"', 'id="chart-level"', 'id="chart-ph"', 'Prec mm', 'Rad W/m²', 'Altura flujo m'):
            self.assertNotIn(absent, html, absent)
        for present in ('id="chart-temp-hum"', 'id="chart-wind"', 'Velocidad del viento'):
            self.assertIn(present, html, present)
        # Vista pública: igual, y la tabla JS solo recibe las variables habilitadas
        self.client.logout()
        resp = self.client.get(reverse('hidromet:public_detail', args=[st.pk]))
        html = resp.content.decode()
        for absent in ('id="chart-rain"', 'id="chart-rad"', 'id="chart-level"'):
            self.assertNotIn(absent, html, absent)
        cfg = html[html.index('id="hm-table-cfg"'):]
        cfg = json.loads(cfg[cfg.index('>') + 1:cfg.index('</script>')])
        self.assertEqual({k: v for k, v in cfg.items() if k != 'file'},
                         {'level': False, 'ph': False, 'tw': False, 'th': True, 'rain': False,
                          'rad': False, 'ws': True, 'wd': False})

    def test_db_trigger_converts_mm_on_insert(self):
        from django.db import connection
        self.station.LevelTare = 6.141
        self.station.save()
        with connection.cursor() as cur:
            # Como un cliente antiguo: LV en mm y altura calculada sin convertir
            cur.execute('INSERT INTO hidromet_hydroreading ("Station_id","DateCreate","RawDistance","WaterLevel") '
                        'VALUES (%s, now(), %s, %s) RETURNING id', [self.station.pk, 2662.2, 6.141 - 2662.2])
            mm_id = cur.fetchone()[0]
            cur.execute('INSERT INTO hidromet_hydroreading ("Station_id","DateCreate","RawDistance","WaterLevel") '
                        'VALUES (%s, now(), %s, %s) RETURNING id', [self.station.pk, 2.5, 3.641])
            m_id = cur.fetchone()[0]
        r = HydroReading.objects.get(pk=mm_id)
        self.assertAlmostEqual(r.RawDistance, 2.6622)
        self.assertAlmostEqual(r.WaterLevel, 3.4788)
        r = HydroReading.objects.get(pk=m_id)          # ya en metros: sin cambios
        self.assertAlmostEqual(r.RawDistance, 2.5)
        self.assertAlmostEqual(r.WaterLevel, 3.641)

    def test_rain_counter_difference(self):
        # RA es un contador acumulado: vaciadas del intervalo = RA actual − RA anterior
        t0 = datetime.utcnow() + timedelta(minutes=1)   # más recientes que las del setUp
        mk = lambda mins, ra: HydroReading.objects.create(
            Station=self.station, DateCreate=t0 + timedelta(minutes=mins),
            LocalTimestamp=t0 + timedelta(minutes=mins), RainTips=ra)
        first = mk(0, 10)
        self.assertIsNone(first.RainTipsInterval)          # sin lectura anterior
        self.assertIsNone(first.Precipitation)
        r = mk(30, 14)
        self.assertEqual(r.RainTipsInterval, 4)
        self.assertAlmostEqual(r.Precipitation, 1.296)
        r = mk(60, 14)
        self.assertEqual(r.RainTipsInterval, 0)
        self.assertAlmostEqual(r.Precipitation, 0)
        r = mk(90, 3)                                       # el contador bajó: reinicio del equipo
        self.assertEqual(r.RainTipsInterval, 3)
        self.assertAlmostEqual(r.Precipitation, 0.972)
        html = self.client.get(reverse('hidromet:station_detail', args=[self.station.pk])).content.decode()
        self.assertIn('contador RA: 3', html)

    def _run_client(self, msg, before, after):
        import sys, json as _json, importlib
        sys.path.insert(0, 'scripts/HIDROMET')
        client = importlib.import_module('client')
        captured = []
        st = {'id': self.station.pk, 'Status': 'Active', 'TimeSleep': '30m', 'LevelTare': None,
              'LevelWarning': None, 'LevelCritical': None, 'RainMmPerTip': 0.324,
              'HasTempHumidity': True, 'HasWindSpeed': False, 'HasWindDirection': False,
              'HasSolarRadiation': False, 'HasPrecipitation': True, 'HasWaterLevel': False,
              'HasWaterPH': False, 'HasWaterTemp': False}
        orig = (client._get_station, client.db_exec, client._reply, client._rain_neighbor)
        client._get_station = lambda mac: st
        client.db_exec = lambda sql, params=None: captured.append((sql, params))
        client._reply = lambda *a, **k: None
        client._rain_neighbor = lambda sid, ts, before=True: (before_row if before else after_row)
        before_row, after_row = before, after
        try:
            client._process(None, client.TOPIC_DATA, _json.dumps(msg).encode())
        finally:
            client._get_station, client.db_exec, client._reply, client._rain_neighbor = orig
        return captured

    def _insert_values(self, captured):
        sql, params = [c for c in captured if 'INSERT INTO "hidromet_hydroreading"' in c[0]][0]
        cols = sql[sql.index('(') + 1:sql.index(')')].replace('"', '').replace('\n', '').split(',')
        return dict(zip([c.strip() for c in cols], params))

    def test_client_rain_counter(self):
        msg = {"type": "weatherStationData", "mac": "0C:DC:7E:62:18:28", "conn": "LTE", "BO": 84,
               "timestamp": "2026-12-14T17:05:39", "WV": "2.51", "WD": "157.3", "RA": 11, "vB": "3.99"}
        v = self._insert_values(self._run_client(msg, before=(1, 7), after=None))
        self.assertEqual(v['RainTips'], 11)
        self.assertEqual(v['RainTipsInterval'], 4)          # 11 − 7
        self.assertAlmostEqual(v['Precipitation'], 1.296)
        # Lectura reenviada que llega tarde: se recalcula la siguiente (RA 20 → 20 − 11 = 9)
        captured = self._run_client(msg, before=(1, 7), after=(2, 20))
        upd = [c for c in captured if c[0].startswith('UPDATE')]
        self.assertEqual(upd[0][1], (9, 2.916, 2))
        # Sin lectura anterior: intervalo desconocido
        v = self._insert_values(self._run_client(msg, before=None, after=None))
        self.assertIsNone(v['RainTipsInterval'])
        self.assertIsNone(v['Precipitation'])

    def test_rain_reset_id_generation(self):
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo('America/Lima')).strftime('%Y-%m-%d')
        self.station.RainResetPending = True
        self.station.save()
        self.assertEqual(self.station.RainResetId, today + '-01')
        self.station.save()                                  # sigue pendiente: mismo id
        self.assertEqual(self.station.RainResetId, today + '-01')
        # Enviado (lo desactiva el cliente) y se vuelve a pedir el mismo día → -02
        HydroStation.objects.filter(pk=self.station.pk).update(RainResetPending=False)
        self.station.refresh_from_db()
        self.station.RainResetPending = True
        self.station.save()
        self.assertEqual(self.station.RainResetId, today + '-02')

    def test_rain_reset_from_update_form(self):
        resp = self._update_station(RainResetPending='on')
        self.assertEqual(resp.status_code, 302)
        self.station.refresh_from_db()
        self.assertTrue(self.station.RainResetPending)
        self.assertTrue(self.station.RainResetId)
        html = self.client.get(reverse('hidromet:station_update', args=[self.station.pk])).content.decode()
        self.assertIn('Pendiente', html)

    def test_client_sends_reset_once(self):
        import sys, json as _json, importlib
        sys.path.insert(0, 'scripts/HIDROMET')
        client = importlib.import_module('client')
        st = {'id': 7, 'Status': 'Active', 'TimeSleep': '10m', 'HasTempHumidity': True, 'HasWindSpeed': True,
              'HasWindDirection': False, 'HasSolarRadiation': False, 'HasPrecipitation': True,
              'HasWaterLevel': False, 'HasWaterPH': False, 'HasWaterTemp': False,
              'RainResetPending': True, 'RainResetId': '2026-12-15-01'}
        sent, execs = [], []

        class Info: rc = 0

        class FakeMqtt:
            def publish(self, topic, payload, qos=0):
                sent.append(_json.loads(payload)); return Info()

        orig = client.db_exec
        client.db_exec = lambda sql, params=None: execs.append((sql, params))
        try:
            client._reply(FakeMqtt(), 'A8:42:E3:8F:49:EC', st)
            self.assertEqual(sent[0]['resetRain'], '2026-12-15-01')
            self.assertTrue(any('"RainResetPending" = false' in sql for sql, _ in execs))
            # Sin reinicio pendiente: no se envía resetRain ni se actualiza nada
            sent.clear(); execs.clear()
            client._reply(FakeMqtt(), 'A8:42:E3:8F:49:EC', dict(st, RainResetPending=False))
            self.assertNotIn('resetRain', sent[0])
            self.assertEqual(execs, [])
        finally:
            client.db_exec = orig

    def test_public_pages_render_anonymous(self):
        self.client.logout()
        resp = self.client.get(reverse('hidromet:public'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Rio Vilcanota')
        for days in ('7', '0', 'abc'):
            resp = self.client.get(reverse('hidromet:public_detail', args=[self.station.pk]), {'days': days})
            self.assertEqual(resp.status_code, 200)

    def test_access_control(self):
        self.client.force_login(self.no_access)
        resp = self.client.get(reverse('hidromet:dashboard'))
        self.assertRedirects(resp, reverse('user_app:no_access'), fetch_redirect_response=False)

        # Una estación de otra compañía no es accesible
        self.client.force_login(self.user)
        resp = self.client.get(reverse('hidromet:station_detail', args=[self.foreign_station.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_create_station_and_reading(self):
        resp = self.client.post(reverse('hidromet:station_add'), {
            'Owner': self.user.pk, 'StationName': 'Quebrada Honda', 'WaterBodyType': 'Quebrada',
            'TimeSleep': '15m', 'Status': 'Active', 'HasWaterLevel': 'on',
            'LevelWarning': '1', 'LevelCritical': '2',
        })
        self.assertEqual(resp.status_code, 302)
        st = HydroStation.objects.get(StationName='Quebrada Honda')

        resp = self.client.post(reverse('hidromet:reading_add'), {
            'Station': st.pk, 'DateCreate': '2026-10-02T10:00', 'RawDistance': '0.85', 'WaterPH': '7.1',
        })
        self.assertEqual(resp.status_code, 302)
        r = HydroReading.objects.get(Station=st)
        self.assertEqual(r.DateCreate, datetime(2026, 10, 2, 15, 0))  # Lima → UTC
        self.assertIsNone(r.WaterLevel)  # estación sin tara: no se puede calcular la altura

    def test_invalid_thresholds_and_ph(self):
        resp = self.client.post(reverse('hidromet:station_add'), {
            'Owner': self.user.pk, 'StationName': 'X', 'WaterBodyType': 'Rio',
            'TimeSleep': '15m', 'Status': 'Active', 'LevelWarning': '3', 'LevelCritical': '2',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(HydroStation.objects.filter(StationName='X').exists())

        resp = self.client.post(reverse('hidromet:reading_add'), {
            'Station': self.station.pk, 'DateCreate': '2026-10-02T10:00', 'WaterPH': '15',
        })
        self.assertEqual(resp.status_code, 200)

    def test_report_and_csv(self):
        today = datetime.utcnow().date()
        data = {'date_from': (today - timedelta(days=2)).isoformat(), 'date_to': today.isoformat()}
        resp = self.client.post(reverse('hidromet:report'), data)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['total'], 3)

        resp = self.client.post(reverse('hidromet:report'), dict(data, download='1'))
        self.assertEqual(resp['Content-Type'], 'text/csv; charset=utf-8')
        body = resp.content.decode('utf-8-sig')
        self.assertIn('Distancia medida (m),Altura del flujo (m)', body)
        self.assertIn('Rio Vilcanota', body)

    def test_admin_panel_integration(self):
        resp = self.client.get(reverse('user_app:admin_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['hm_stations_count'], 1)
        self.assertEqual(resp.context['hm_level_alerts'], 1)
        self.assertContains(resp, reverse('hidromet:dashboard'))

    def test_django_admin(self):
        su = User.objects.create_superuser('root', 'root@test.com', 'pass1234')
        self.client.force_login(su)
        for url in ('admin:hidromet_hydrostation_changelist', 'admin:hidromet_hydroreading_changelist',
                    'admin:hidromet_hydrostation_add'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(reverse(url)).status_code, 200)
