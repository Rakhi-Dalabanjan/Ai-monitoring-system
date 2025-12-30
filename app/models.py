from . import db
from flask_login import UserMixin
from . import login_manager
from datetime import datetime, timedelta
import threading

# ========= In-Memory OTP Store =========
otp_store = {}  # { email: {otp, expires_at} }

def set_otp(email, otp, ttl=300):
    expires_at = datetime.utcnow() + timedelta(seconds=ttl)
    otp_store[email] = {"otp": otp, "expires_at": expires_at}
    threading.Timer(ttl, lambda: otp_store.pop(email, None)).start()

def get_otp(email):
    record = otp_store.get(email)
    if record and datetime.utcnow() < record["expires_at"]:
        return record["otp"]
    otp_store.pop(email, None)
    return None

# ========= Association Tables =========
user_section = db.Table('user_section',
    db.Column('user_id', db.Integer, db.ForeignKey('user.id'), primary_key=True),
    db.Column('section_id', db.Integer, db.ForeignKey('section.id'), primary_key=True)
)

section_camera = db.Table('section_camera',
    db.Column('section_id', db.Integer, db.ForeignKey('section.id'), primary_key=True),
    db.Column('camera_id', db.Integer, db.ForeignKey('camera.id'), primary_key=True)
)

# ========= Models =========
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    sections = db.relationship('Section', secondary=user_section, backref='users')

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

class Camera(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    rtsp_url = db.Column(db.String(500), nullable=False)
    stream_type = db.Column(db.String(50), default='rtsp')  # rtsp, http, hls, webrtc, file
    resolution = db.Column(db.String(20), default='720p')  # 720p, 1080p, 4K
    fps = db.Column(db.Integer, default=25)  # frames per second
    is_active = db.Column(db.Boolean, default=True)
    username = db.Column(db.String(100), nullable=True)  # for authenticated streams
    password = db.Column(db.String(100), nullable=True)  # for authenticated streams
    port = db.Column(db.Integer, nullable=True)  # custom port if needed
    backup_url = db.Column(db.String(500), nullable=True)  # backup stream URL
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def get_stream_url(self):
        """Get the appropriate stream URL based on stream type"""
        # Default to 'rtsp' if stream_type is None
        stream_type = self.stream_type or 'rtsp'
        
        if stream_type == 'rtsp':
            # Check if URL already contains credentials (username:password@)
            if '@' in self.rtsp_url and '://' in self.rtsp_url:
                # URL already has credentials embedded, use as-is
                return self.rtsp_url
            elif self.username and self.password:
                # Add authentication to RTSP URL from separate fields
                if '://' in self.rtsp_url:
                    protocol, rest = self.rtsp_url.split('://', 1)
                    return f"{protocol}://{self.username}:{self.password}@{rest}"
            return self.rtsp_url
        elif stream_type == 'http':
            return self.rtsp_url  # HTTP streams use the same URL field
        elif stream_type == 'hls':
            return self.rtsp_url  # HLS streams use the same URL field
        elif stream_type == 'file':
            return self.rtsp_url  # File paths use the same URL field
        else:
            return self.rtsp_url
    
    @staticmethod
    def parse_rtsp_url(full_url):
        """
        Parse a complete RTSP URL and extract components
        Example: rtsp://user:pass@192.168.1.138:554/stream1
        Returns: (base_url, username, password)
        """
        if not full_url or '://' not in full_url:
            return full_url, None, None
            
        try:
            protocol, rest = full_url.split('://', 1)
            
            if '@' in rest:
                # Has credentials
                auth_part, url_part = rest.split('@', 1)
                
                if ':' in auth_part:
                    username, password = auth_part.split(':', 1)
                    base_url = f"{protocol}://{url_part}"
                    return base_url, username, password
                else:
                    # Only username, no password
                    username = auth_part
                    base_url = f"{protocol}://{url_part}"
                    return base_url, username, None
            else:
                # No credentials in URL
                return full_url, None, None
                
        except Exception:
            # If parsing fails, return original URL
            return full_url, None, None
    
    def set_from_complete_url(self, complete_url):
        """
        Set camera properties from a complete RTSP URL with embedded credentials
        Example: rtsp://tapo1234:TEXT12345@192.168.1.138:554/stream1
        """
        base_url, username, password = self.parse_rtsp_url(complete_url)
        
        # Update the camera properties
        self.rtsp_url = base_url
        if username:
            self.username = username
        if password:
            self.password = password
    
    @property
    def effective_stream_type(self):
        """Get stream type with default"""
        return self.stream_type or 'rtsp'
    
    @property
    def effective_fps(self):
        """Get FPS with default"""
        return self.fps or 25
    
    @property
    def effective_resolution(self):
        """Get resolution with default"""
        return self.resolution or '720p'

    def __repr__(self):
        return f"<Camera {self.name}>"

class Section(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    cameras = db.relationship('Camera', secondary=section_camera, backref='sections')

    def __repr__(self):
        return f"<Section {self.name}>"

class ContactQuery(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20), nullable=True)
    email = db.Column(db.String(120), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, server_default=db.func.now())


class MotionAlert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    camera_id = db.Column(db.Integer, db.ForeignKey('camera.id'), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    snapshot_path = db.Column(db.String(255), nullable=False)
    motion_level = db.Column(db.Float, nullable=True)  # Percentage of changed pixels
    is_read = db.Column(db.Boolean, default=False)
    
    camera = db.relationship('Camera', backref=db.backref('motion_alerts', lazy=True))

    def __repr__(self):
        return f"<MotionAlert {self.id} from Camera {self.camera_id} at {self.timestamp}>"
