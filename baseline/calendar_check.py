"""Narrow consistency check on the published example in Rallly #1789.
No live instance, email or ICS library involved. Not an ICS parser.
"""
from datetime import datetime, timezone, timedelta
import json
def check(wall, utc, offset=None):
    if offset is None:
        return {'result':'UNKNOWN','reason':'local time convention not agreed'}
    local=datetime.strptime(wall,'%Y-%m-%d %H:%M')
    instant=datetime.strptime(utc,'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    converted=instant.astimezone(timezone(timedelta(hours=offset))).replace(tzinfo=None)
    minutes=int((converted-local).total_seconds()/60)
    return dict(expected=wall,export_utc=utc,offset_hours=offset,display=converted.strftime('%Y-%m-%d %H:%M'),
                delta_minutes=minutes,result='PASS' if minutes==0 else 'CONFLICT')
def main():
    print(json.dumps(dict(source='https://github.com/lukevella/rallly/issues/1789',
            interpretation='Local wall times are assumed to refer to UTC-04 on this date, as described by the reporter.',
            reported=[check('2025-07-10 18:00','20250710T180000Z',-4),check('2025-07-10 19:30','20250710T193000Z',-4)],
            constructed_control=[check('2025-07-10 18:00','20250710T220000Z',-4),check('2025-07-10 19:30','20250710T233000Z',-4)],
            unspecified=check('2025-07-10 18:00','20250710T180000Z')),indent=2))
if __name__=='__main__':main()
