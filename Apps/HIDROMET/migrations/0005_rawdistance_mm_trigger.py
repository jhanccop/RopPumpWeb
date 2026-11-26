from django.db import migrations

# El sensor de nivel envía LV en milímetros; en BD RawDistance/WaterLevel van en metros.
# Este trigger garantiza la conversión en el momento de la inserción, sin depender de qué
# versión del cliente MQTT esté corriendo: si RawDistance > 50 (imposible en metros para
# este sensor) se interpreta como mm, se pasa a m y se recalcula la altura del flujo con la
# tara vigente de la estación. Valores ya en metros no se modifican.
CREATE_SQL = """
CREATE OR REPLACE FUNCTION hidromet_rawdistance_mm_to_m() RETURNS trigger AS $$
DECLARE
    tare double precision;
BEGIN
    IF NEW."RawDistance" IS NOT NULL AND NEW."RawDistance" > 50 THEN
        NEW."RawDistance" := round((NEW."RawDistance" / 1000.0)::numeric, 4);
        SELECT "LevelTare" INTO tare FROM hidromet_hydrostation WHERE id = NEW."Station_id";
        IF tare IS NOT NULL THEN
            NEW."WaterLevel" := round((tare - NEW."RawDistance")::numeric, 4);
        ELSE
            NEW."WaterLevel" := NULL;
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS hidromet_rawdistance_mm_to_m ON hidromet_hydroreading;
CREATE TRIGGER hidromet_rawdistance_mm_to_m
    BEFORE INSERT OR UPDATE OF "RawDistance" ON hidromet_hydroreading
    FOR EACH ROW EXECUTE PROCEDURE hidromet_rawdistance_mm_to_m();

-- Corrige lecturas ya guardadas en mm (el UPDATE dispara la conversión)
UPDATE hidromet_hydroreading SET "RawDistance" = "RawDistance" WHERE "RawDistance" > 50;
"""

DROP_SQL = """
DROP TRIGGER IF EXISTS hidromet_rawdistance_mm_to_m ON hidromet_hydroreading;
DROP FUNCTION IF EXISTS hidromet_rawdistance_mm_to_m();
"""


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute(CREATE_SQL)


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute(DROP_SQL)


class Migration(migrations.Migration):

    dependencies = [
        ('hidromet', '0004_hydrostation_simphone'),
    ]

    operations = [
        migrations.RunPython(create_trigger, drop_trigger),
    ]
