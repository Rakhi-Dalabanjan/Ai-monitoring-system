import sys
sys.path.insert(0, r'C:\Users\Rakhi\OneDrive\Desktop\college project\Land_Monitoring_Flask')
from app import create_app
from app.models import MotionAlert
import json

app = create_app()
with app.app_context():
    alerts = MotionAlert.query.order_by(MotionAlert.timestamp.desc()).all()
    out = [{'id': a.id, 'camera_id': a.camera_id, 'snapshot': a.snapshot_path, 'motion_level': a.motion_level, 'is_read': a.is_read, 'ts': a.timestamp.isoformat()} for a in alerts]
    print(json.dumps(out, indent=2, default=str))
