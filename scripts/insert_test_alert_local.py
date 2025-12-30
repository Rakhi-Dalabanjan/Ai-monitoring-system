import sys
sys.path.insert(0, r'C:\Users\Rakhi\OneDrive\Desktop\college project\Land_Monitoring_Flask')
from app import create_app, db
from app.models import MotionAlert, Camera
from datetime import datetime
import os

app = create_app()

with app.app_context():
    # Use camera ID 1 (adjust if you have a different camera id)
    cam_id = 1
    camera = Camera.query.get(cam_id)
    if not camera:
        print(f"Camera {cam_id} not found in DB")
        sys.exit(1)

    # Prepare snapshot directory
    snapshot_dir = os.path.join('app', 'static', 'motion_snapshots')
    os.makedirs(snapshot_dir, exist_ok=True)

    # Create a placeholder PNG
    try:
        import cv2
        import numpy as np
        img = np.zeros((360, 640, 3), dtype=np.uint8)
        cv2.putText(img, f"Test Alert Cam {cam_id}", (50, 180), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255,255,255), 2)
        filename = f"camera_{cam_id}_test_local_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.jpg"
        filepath = os.path.join(snapshot_dir, filename)
        cv2.imwrite(filepath, img)
        snapshot_path = f"motion_snapshots/{filename}"
    except Exception as e:
        print("Warning: OpenCV not available or error creating image; proceeding without snapshot", e)
        snapshot_path = None

    alert = MotionAlert(camera_id=cam_id, timestamp=datetime.utcnow(), snapshot_path=snapshot_path, motion_level=55.0, is_read=False)
    db.session.add(alert)
    db.session.commit()

    print(f"Inserted test alert id={alert.id} for camera {cam_id}, snapshot={snapshot_path}")
