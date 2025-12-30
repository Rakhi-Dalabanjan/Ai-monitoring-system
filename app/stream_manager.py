import threading
import subprocess
import io
import time
import cv2
import numpy as np
import logging
import queue
import concurrent.futures
import requests
from urllib.parse import urlparse
import os

# Try to import mediapipe, but make it optional
try:
    import mediapipe as mp
    MEDIAPIPE_AVAILABLE = True
except ImportError:
    mp = None
    MEDIAPIPE_AVAILABLE = False
    print("Warning: MediaPipe not available. Activity recognition will be disabled.")

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Audio stream worker for real-time audio streaming from RTSP
class AudioStreamWorker(threading.Thread):
    def __init__(self, stream_url, camera_id):
        super().__init__()
        self.stream_url = stream_url
        self.camera_id = camera_id
        self.running = True
        self.audio_buffer = io.BytesIO()
        self.lock = threading.Lock()
        self.daemon = True
        self.process = None

    def run(self):
        # FFmpeg command to extract audio from RTSP and output as AAC
        cmd = [
            'ffmpeg',
            '-i', self.stream_url,
            '-vn',  # no video
            '-acodec', 'aac',
            '-f', 'adts',
            '-'
        ]
        try:
            self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            while self.running:
                data = self.process.stdout.read(4096)
                if not data:
                    break
                with self.lock:
                    self.audio_buffer.write(data)
        except Exception as e:
            logger.error(f"Error in audio stream for camera {self.camera_id}: {e}")

    def get_audio_chunk(self):
        with self.lock:
            self.audio_buffer.seek(0)
            chunk = self.audio_buffer.read()
            self.audio_buffer = io.BytesIO()
        return chunk

    def stop(self):
        self.running = False
        if self.process:
            self.process.terminate()
        try:
            self.join(timeout=2)
        except:
            pass

    def is_alive(self):
        return super().is_alive()

    def touch(self):
        pass

# Helper to detect ESP32 stream URL
def is_esp32_stream(url):
    """Enhanced ESP32 stream detection"""
    if not url:
        return False
    url_lower = url.lower()
    return any([
        "81/stream" in url_lower,
        "esp32" in url_lower,
        "mjpeg" in url_lower,
        ":81" in url and "stream" in url_lower,
        url_lower.startswith('http') and ('cam' in url_lower or 'camera' in url_lower)
    ])

def validate_stream_url(url):
    """Validate and potentially fix ESP32 stream URLs"""
    if not url:
        return url
        
    # Ensure proper protocol
    if not url.startswith(('http://', 'https://', 'rtsp://')):
        url = 'http://' + url
    
    # Fix common ESP32 URL issues
    if is_esp32_stream(url):
        # Ensure ESP32 URLs end with /stream
        if not url.endswith('/stream') and '/stream' not in url:
            if url.endswith('/'):
                url += 'stream'
            else:
                url += '/stream'
    
    return url

class StreamManager:
    def __init__(self, app=None):
        self.streams = {}  # camera_id: StreamWorker
        self.connection_pool = concurrent.futures.ThreadPoolExecutor(max_workers=10)
        self.app = app

    def get_or_start_stream(self, camera_id, stream_url, stream_type='rtsp', camera_config=None):
        restart = False
        if camera_id in self.streams:
            worker = self.streams[camera_id]
            # Restart if URL or type changed, or thread is dead
            if worker.stream_url != stream_url or worker.stream_type != stream_type or not worker.is_alive():
                logger.info(f"Restarting stream for camera {camera_id} - URL or type changed")
                worker.stop()
                restart = True
        else:
            restart = True

        if restart:
            self.streams[camera_id] = StreamWorker(stream_url, camera_id, stream_type, camera_config, self.app)
            self.streams[camera_id].start()
        self.streams[camera_id].touch()
        return self.streams[camera_id]

    def stop_stream(self, camera_id):
        if camera_id in self.streams:
            self.streams[camera_id].stop()
            del self.streams[camera_id]

    def get_stream_status(self, camera_id):
        """Get the status of a specific stream"""
        if camera_id in self.streams:
            stream = self.streams[camera_id]
            if stream.is_alive():
                status = {
                    'active': True,
                    'has_frame': stream.get_frame() is not None,
                    'last_access': stream.last_access,
                    'stream_type': stream.stream_type
                }
                # Add motion detection status if enabled
                if stream.enable_motion_detection:
                    status['motion_status'] = stream.get_motion_status()
                return status
        return {'active': False, 'has_frame': False, 'last_access': None}

    def cleanup_inactive_streams(self):
        """Clean up streams that haven't been accessed recently"""
        current_time = time.time()
        inactive_streams = []
        
        for camera_id, stream in list(self.streams.items()):
            if current_time - stream.last_access > 180:  # 3 minutes instead of 5
                inactive_streams.append(camera_id)
        
        for camera_id in inactive_streams:
            logger.info(f"Cleaning up inactive stream {camera_id}")
            self.stop_stream(camera_id)

    def get_motion_status(self, camera_id):
        """Get motion detection status for a specific camera"""
        if camera_id in self.streams and self.streams[camera_id].is_alive():
            return self.streams[camera_id].get_motion_status()
        return {'error': 'Camera not active or not found'}

    def toggle_motion_detection(self, camera_id, enable=None):
        """Toggle motion detection for a specific camera"""
        if camera_id in self.streams and self.streams[camera_id].is_alive():
            return self.streams[camera_id].toggle_motion_detection(enable)
        return False

    def set_motion_threshold(self, camera_id, threshold):
        """Set motion detection threshold for a specific camera"""
        if camera_id in self.streams and self.streams[camera_id].is_alive():
            self.streams[camera_id].set_motion_threshold(threshold)
            return True
        return False

    def set_motion_sensitivity(self, camera_id, sensitivity):
        """Set motion detection sensitivity for a specific camera"""
        if camera_id in self.streams and self.streams[camera_id].is_alive():
            return self.streams[camera_id].set_motion_sensitivity(sensitivity)
        return False

    def get_motion_alerts(self, camera_id, limit=50):
        """Get recent motion alerts for a specific camera"""
        if camera_id in self.streams and self.streams[camera_id].is_alive():
            stream = self.streams[camera_id]
            significant_events = [
                event for event in stream.motion_events 
                if event.get('significant', False)
            ]
            return significant_events[-limit:] if significant_events else []
        return []

    def clear_motion_alerts(self, camera_id):
        """Clear motion alerts for a specific camera"""
        if camera_id in self.streams and self.streams[camera_id].is_alive():
            stream = self.streams[camera_id]
            cleared_count = len(stream.motion_events)
            stream.motion_events = []
            stream.last_significant_motion = 0
            return cleared_count
        return 0

    def delete_motion_alert(self, camera_id, alert_timestamp):
        """Delete a specific motion alert"""
        if camera_id in self.streams and self.streams[camera_id].is_alive():
            stream = self.streams[camera_id]
            original_count = len(stream.motion_events)
            # Filter out the alert with matching timestamp
            stream.motion_events = [
                event for event in stream.motion_events 
                if event.get('timestamp') != alert_timestamp
            ]
            return original_count > len(stream.motion_events)
        return False

    def clear_all_motion_data(self):
        """Clear all motion alerts for all cameras"""
        total_cleared = 0
        for camera_id in self.streams:
            if self.streams[camera_id].is_alive():
                stream = self.streams[camera_id]
                total_cleared += len(stream.motion_events)
                stream.motion_events = []
                stream.last_significant_motion = 0
        return total_cleared

    def get_unread_alerts_count(self):
        """Get count of unread motion alerts from database"""
        try:
            from .models import MotionAlert
            return MotionAlert.query.filter_by(is_read=False).count()
        except Exception as e:
            logger.error(f"Error getting unread alerts count: {e}")
            return 0

    def mark_alerts_as_read(self, alert_ids=None):
        """Mark specific alerts or all alerts as read"""
        try:
            from .models import MotionAlert
            from . import db
            
            if alert_ids:
                # Mark specific alerts as read
                MotionAlert.query.filter(MotionAlert.id.in_(alert_ids)).update(
                    {MotionAlert.is_read: True}, synchronize_session=False
                )
            else:
                # Mark all alerts as read
                MotionAlert.query.update({MotionAlert.is_read: True}, synchronize_session=False)
            
            db.session.commit()
            return True
        except Exception as e:
            logger.error(f"Error marking alerts as read: {e}")
            return False

stream_manager = None

def init_stream_manager(app):
    """Initialize the stream manager with app context"""
    global stream_manager
    stream_manager = StreamManager(app)


class StreamWorker(threading.Thread):
    def __init__(self, stream_url, camera_id, stream_type='rtsp', camera_config=None, app=None):
        super().__init__()
        self.stream_url = stream_url
        self.camera_id = camera_id
        self.stream_type = stream_type
        self.camera_config = camera_config or {}
        self.app = app
        self.last_access = time.time()
        self.frame = None
        self.running = True
        self.lock = threading.Lock()
        self.cap = None
        self.daemon = True  # Dies when main thread dies
        self.connection_timeout = 15  # seconds
        # Increase frame queue to allow smoother buffering under load
        self.frame_queue = queue.Queue(maxsize=8)  # Increased buffer size

        # Motion detection properties - Enhanced for better far-distance detection
        self.enable_motion_detection = camera_config.get('motion_detection', True)
        self.motion_detected = False
        self.bg_subtractor = None
        
        # Adaptive motion thresholds based on sensitivity
        sensitivity = camera_config.get('motion_sensitivity', 'medium')
        if sensitivity == 'high':
            self.motion_threshold = 500  # High sensitivity for far objects
            self.motion_stability_threshold = 3
            self.motion_min_duration = 0.5
            self.motion_cooldown = 5
            self.motion_area_threshold = 1  # Detect single motion areas
        elif sensitivity == 'medium':
            self.motion_threshold = 1500  # Medium sensitivity
            self.motion_stability_threshold = 8
            self.motion_min_duration = 1.5
            self.motion_cooldown = 10
            self.motion_area_threshold = 2  # Require 2 motion areas
        else:  # low
            self.motion_threshold = 3000  # Lower sensitivity for major motion only
            self.motion_stability_threshold = 15
            self.motion_min_duration = 2.5
            self.motion_cooldown = 20
            self.motion_area_threshold = 3  # Require 3 motion areas
        
        # Override with custom threshold if provided
        self.motion_threshold = camera_config.get('motion_threshold', self.motion_threshold)
        
        self.motion_events = []  # Store recent motion events for dedicated page
        self.last_significant_motion = 0  # Timestamp of last significant motion
        self.motion_start_time = None
        self.consecutive_motion_frames = 0
        self.motion_sensitivity = sensitivity
        
        # Enhanced motion detection features
        self.motion_roi = camera_config.get('motion_roi')  # Region of Interest for motion detection
        self.motion_mask = None  # Motion mask for excluding certain areas
        self.far_motion_enhancement = True  # Enable far motion detection enhancement
        self.motion_history = []  # Track motion patterns for better detection
        
        # Initialize background subtractor if motion detection is enabled
        if self.enable_motion_detection:
            # Optimized for detecting both near and far motion
            if sensitivity == 'high':
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=300,  # Shorter history for faster adaptation to far objects
                    varThreshold=16,  # Lower threshold for detecting subtle movement
                    detectShadows=True
                )
            elif sensitivity == 'medium':
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=500,  # Medium history
                    varThreshold=32,  # Medium threshold
                    detectShadows=True
                )
            else:  # low
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=1000,  # Longer history for stability
                    varThreshold=64,  # Higher threshold for major motion only
                    detectShadows=True
                )
        
        # Initialize MediaPipe Pose for activity recognition (if available)
        if MEDIAPIPE_AVAILABLE:
            self.pose = mp.solutions.pose.Pose(static_image_mode=False, min_detection_confidence=0.5, min_tracking_confidence=0.5)
            self.activity_label = None
            self.activity_history = []  # For smoothing
            self.confidence_threshold = 0.7  # Minimum confidence for activity classification
            self.previous_keypoints = None
            self.velocity_history = []
            self.frame_history = []  # For motion analysis
            self.activity_sessions = {}  # Store learned activity patterns
            self.keypoint_confidence = []  # Track keypoint detection confidence
            self.load_activity_patterns()  # Load learned patterns from previous sessions
        else:
            self.pose = None
            self.activity_label = "MediaPipe not available"

    def get_opencv_backend(self):
        """Get the appropriate OpenCV backend based on stream type"""
        if self.stream_type == 'rtsp':
            return cv2.CAP_FFMPEG
        elif self.stream_type == 'http':
            return cv2.CAP_FFMPEG
        elif self.stream_type == 'hls':
            return cv2.CAP_FFMPEG
        elif self.stream_type == 'file':
            return cv2.CAP_FFMPEG
        else:
            return cv2.CAP_ANY

    def setup_capture_properties(self):
        """Setup capture properties based on stream type and configuration"""
        if not self.cap:
            return
            
        try:
            # Set buffer size to reduce latency
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            
            # Set FPS if specified
            if 'fps' in self.camera_config:
                self.cap.set(cv2.CAP_PROP_FPS, self.camera_config['fps'])
            
            # Set resolution if specified
            if 'resolution' in self.camera_config:
                res = self.camera_config['resolution']
                if res == '720p':
                    self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                    self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                elif res == '1080p':
                    self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
                    self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
                elif res == '4K':
                    self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 3840)
                    self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 2160)
            
            # HTTP/MJPEG specific settings
            if self.stream_type == 'http':
                self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc('M', 'J', 'P', 'G'))
            
        except Exception as e:
            logger.warning(f"Could not set capture properties for camera {self.camera_id}: {e}")

    def validate_stream_url(self):
        """Validate stream URL based on type"""
        try:
            if self.stream_type == 'http':
                # Test HTTP stream accessibility
                try:
                    response = requests.head(self.stream_url, timeout=10)
                    return response.status_code in [200, 404]  # 404 might be valid for some MJPEG streams
                except:
                    # If HEAD fails, try GET with small range
                    try:
                        response = requests.get(self.stream_url, timeout=10, stream=True)
                        return response.status_code == 200
                    except:
                        return False
            elif self.stream_type == 'file':
                # Check if file exists
                return os.path.exists(self.stream_url)
            elif self.stream_type in ['rtsp', 'hls']:
                # Basic URL validation for RTSP and HLS
                parsed = urlparse(self.stream_url)
                return parsed.scheme in ['rtsp', 'http', 'https']
            return True
        except Exception as e:
            logger.warning(f"Stream URL validation failed for camera {self.camera_id}: {e}")
            return False

    def run(self):
        logger.info(f"Starting stream worker for camera {self.camera_id}: {self.stream_url} (type: {self.stream_type})")
        
        # Setup capture properties
        if self.cap:
            self.setup_capture_properties()
        
        # Try to connect with timeout
        connection_successful = self.connect_with_timeout()
        
        if not connection_successful:
            logger.error(f"Failed to establish connection for camera {self.camera_id}")
            # Comment out fallback to disable default video
            # self.try_fallback_video()
            if not self.cap or not self.cap.isOpened():
                return

        frame_count = 0
        consecutive_failures = 0
        last_frame_time = time.time()
        skip_interval = 1  # Process every frame for smoother stream
        # Run continuously while worker is running; handle reconnections internally
        while self.running:
            try:
                if not self.cap or not self.cap.isOpened():
                    logger.warning(f"Camera {self.camera_id}: Video capture is not opened, attempting to reconnect...")
                    if not self.connect_with_timeout():
                        # Wait and retry rather than stopping the worker
                        time.sleep(2)
                        continue
                
                success, frame = self.cap.read()
                current_time = time.time()
                
                if not success or frame is None:
                    consecutive_failures += 1
                    logger.warning(f"Camera {self.camera_id}: Failed to read frame {consecutive_failures} times")
                    
                    # If we have too many consecutive failures or no frame for too long
                    if consecutive_failures >= 10 or (current_time - last_frame_time) > 30:
                        logger.warning(f"Camera {self.camera_id}: Too many consecutive failures, attempting reconnection...")
                        # Attempt to reconnect instead of stopping
                        self.cleanup()
                        time.sleep(2)
                        if self.connect_with_timeout():
                            logger.info(f"Camera {self.camera_id}: Reconnection successful")
                            consecutive_failures = 0
                            last_frame_time = current_time
                            continue
                        else:
                            logger.error(f"Camera {self.camera_id}: Reconnection failed, will retry shortly")
                            consecutive_failures = 0
                            time.sleep(5)
                            continue
                
                frame_count += 1
                # Resize frame for smoother processing
                height, width = frame.shape[:2]
                if width > 640:
                    scale = 640 / width
                    new_width = int(width * scale)
                    new_height = int(height * scale)
                    frame = cv2.resize(frame, (new_width, new_height))
                # Skip fewer frames for smoother stream
                if frame_count % skip_interval != 0:
                    continue
                
                # Reset failure counter and update frame time on successful read
                consecutive_failures = 0
                last_frame_time = current_time
                
                # Handle video file looping
                if frame_count > 0 and success and frame is not None:
                    total_frames = self.cap.get(cv2.CAP_PROP_FRAME_COUNT)
                    current_frame = self.cap.get(cv2.CAP_PROP_POS_FRAMES)
                    if total_frames > 0 and current_frame >= total_frames - 1:
                        logger.info(f"Camera {self.camera_id}: Video file ended, restarting from beginning")
                        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                
                # Motion detection processing
                if self.enable_motion_detection and self.bg_subtractor is not None:
                    logger.debug(f"Camera {self.camera_id}: Processing motion detection")
                    self.process_motion_detection(frame)
                else:
                    logger.warning(f"Camera {self.camera_id}: Motion detection disabled or bg_subtractor is None")
                
                # --- Advanced Activity Recognition ---
                activity_label = 'No pose detected'
                confidence = 0.0
                if MEDIAPIPE_AVAILABLE and self.pose:
                    logger.info(f"Camera {self.camera_id}: Processing frame for activity recognition")
                    try:
                        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        results = self.pose.process(rgb_frame)
                        if results.pose_landmarks:
                            keypoints = [(lm.x, lm.y, lm.z) for lm in results.pose_landmarks.landmark]
                            # Get landmarks confidence if available
                            landmarks_confidence = None
                            if hasattr(results.pose_landmarks, 'landmark'):
                                landmarks_confidence = [lm.visibility for lm in results.pose_landmarks.landmark]
                            
                            # Call the recognize_activity function
                            logger.info(f"Camera {self.camera_id}: Calling recognize_activity with {len(keypoints)} keypoints")
                            activity_label, confidence = self.recognize_activity(keypoints, landmarks_confidence)
                            logger.info(f"Camera {self.camera_id}: Activity detected: {activity_label} (confidence: {confidence})")
                            
                            # Learn from confident detections
                            if confidence >= 0.8:
                                logger.info(f"Camera {self.camera_id}: Learning from confident detection: {activity_label}")
                                self.learn_from_detection(activity_label, keypoints, confidence)
                            
                            # Store keypoint confidence for quality assessment
                            if landmarks_confidence:
                                avg_confidence = sum(landmarks_confidence) / len(landmarks_confidence)
                                self.keypoint_confidence.append(avg_confidence)
                                if len(self.keypoint_confidence) > 5:
                                    self.keypoint_confidence.pop(0)
                        else:
                            activity_label = 'No pose detected'
                            confidence = 0.0
                                    
                    except Exception as e:
                        logger.error(f"Activity recognition error: {e}")
                        activity_label = 'Recognition error'
                
                # Enhanced smoothing: only smooth high-confidence predictions
                if MEDIAPIPE_AVAILABLE and hasattr(self, 'confidence_threshold') and confidence >= self.confidence_threshold:
                    if hasattr(self, 'activity_history'):
                        self.activity_history.append(activity_label)
                        if len(self.activity_history) > 15:
                            self.activity_history.pop(0)
                        
                        # Use weighted voting based on confidence
                        if len(self.activity_history) >= 3:
                            smoothed_label = max(set(self.activity_history[-5:]), key=self.activity_history[-5:].count)
                        else:
                            smoothed_label = activity_label
                    else:
                        smoothed_label = activity_label
                else:
                    smoothed_label = activity_label
                
                if hasattr(self, 'activity_label'):
                    self.activity_label = smoothed_label
                
                # Store activity data for API access (no overlay on video)
                # Frontend will fetch this data separately for notifications
                
                # Encode frame as JPEG
                ret, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                
                if ret:
                    with self.lock:
                        self.frame = jpeg.tobytes()
                    
                    # Add to queue for buffering
                    try:
                        if not self.frame_queue.full():
                            self.frame_queue.put(jpeg.tobytes(), block=False)
                    except queue.Full:
                        # Remove oldest frame if queue is full
                        try:
                            self.frame_queue.get_nowait()
                            self.frame_queue.put(jpeg.tobytes(), block=False)
                        except queue.Empty:
                            pass
                else:
                    logger.warning(f"Camera {self.camera_id}: Failed to encode frame as JPEG")
                
                # Check for inactivity timeout (5 minutes instead of 10)
                if time.time() - self.last_access > 300:
                    logger.info(f"Camera {self.camera_id}: Stream inactive for 5 minutes, stopping...")
                    break
                
                # Control frame rate (adaptive based on stream type)
                if self.stream_type == 'rtsp' or self.stream_url.startswith('rtsp://'):
                    time.sleep(0.05)  # ~20 FPS for RTSP
                else:
                    time.sleep(0.033)  # ~30 FPS for video files
                
            except Exception as e:
                logger.error(f"Camera {self.camera_id}: Error in stream processing: {e}")
                consecutive_failures += 1
                # Try to reconnect on repeated exceptions
                if consecutive_failures >= 5:
                    logger.warning(f"Camera {self.camera_id}: Multiple processing errors, attempting reconnect...")
                    self.cleanup()
                    time.sleep(1)
                    if self.connect_with_timeout():
                        consecutive_failures = 0
                        continue
                    else:
                        time.sleep(2)
                        continue
                time.sleep(0.1)

        self.cleanup()
        logger.info(f"Stream worker stopped for camera {self.camera_id}")

    def connect_with_timeout(self):
        """Attempt to connect to stream with timeout (supports multiple stream types)"""
        try:
            logger.info(f"Camera {self.camera_id}: Attempting to connect to {self.stream_url} (type: {self.stream_type})")
            
            # Validate stream URL first
            if not self.validate_stream_url():
                logger.error(f"Camera {self.camera_id}: Invalid stream URL")
                return False
            
            # Use threading to implement timeout for cv2.VideoCapture
            connection_result = queue.Queue()
            
            def connect():
                try:
                    # Try different backends for RTSP streams
                    backends_to_try = [cv2.CAP_FFMPEG, cv2.CAP_GSTREAMER, cv2.CAP_ANY]
                    
                    for backend in backends_to_try:
                        logger.info(f"Camera {self.camera_id}: Trying backend {backend}")
                        cap = cv2.VideoCapture(self.stream_url, backend)
                        
                        # Set buffer size and timeouts
                        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                        cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, self.connection_timeout * 1000)
                        cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 15000)  # Increased timeout
                        
                        # For RTSP, try without forcing codec first
                        if self.stream_type == 'rtsp':
                            # Don't force codec initially, let OpenCV negotiate
                            pass
                        elif self.stream_type == 'http':
                            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc('M', 'J', 'P', 'G'))
                        
                        # Wait for connection to stabilize
                        time.sleep(2)
                        
                        if cap.isOpened():
                            logger.info(f"Camera {self.camera_id}: Backend {backend} opened successfully")
                            break
                        else:
                            logger.warning(f"Camera {self.camera_id}: Backend {backend} failed to open")
                            cap.release()
                            cap = None
                    
                    if not cap or not cap.isOpened():
                        logger.error(f"Camera {self.camera_id}: All backends failed")
                        connection_result.put(None)
                        return
                    
                    if cap.isOpened():
                        # Test if we can actually read a frame (try multiple times)
                        for attempt in range(3):
                            success, frame = cap.read()
                            if success and frame is not None:
                                logger.info(f"Camera {self.camera_id}: Connection successful on attempt {attempt + 1}")
                                connection_result.put(cap)
                                return
                            time.sleep(0.5)
                        
                        logger.warning(f"Camera {self.camera_id}: Connection opened but no frames received")
                        cap.release()
                        connection_result.put(None)
                    else:
                        logger.warning(f"Camera {self.camera_id}: Failed to open connection")
                        connection_result.put(None)
                except Exception as e:
                    logger.error(f"Camera {self.camera_id}: Connection error: {e}")
                    connection_result.put(None)
            
            # Start connection in separate thread
            connection_thread = threading.Thread(target=connect)
            connection_thread.daemon = True
            connection_thread.start()
            
            # Wait for connection with timeout
            try:
                self.cap = connection_result.get(timeout=self.connection_timeout)
                if self.cap:
                    logger.info(f"Camera {self.camera_id}: Successfully connected to {self.stream_type.upper()} stream")
                    return True
                else:
                    logger.error(f"Camera {self.camera_id}: Failed to connect to {self.stream_type.upper()} stream")
                    return False
            except queue.Empty:
                logger.error(f"Camera {self.camera_id}: Connection timeout after {self.connection_timeout} seconds")
                return False
                
        except Exception as e:
            logger.error(f"Camera {self.camera_id}: Error during connection: {e}")
            return False

    def try_fallback_video(self):
        """Try to use fallback video file"""
        fallback_videos = [
            "app/static/images/cctv_video.mp4",
            "app/static/images/test_stream.mp4",
            "app/static/images/CCTV Camera.mp4"
        ]
        
        for video_file in fallback_videos:
            try:
                logger.info(f"Camera {self.camera_id}: Attempting fallback to {video_file}")
                self.cap = cv2.VideoCapture(video_file)
                if self.cap.isOpened():
                    # Test read
                    success, frame = self.cap.read()
                    if success and frame is not None:
                        logger.info(f"Camera {self.camera_id}: Successfully connected to fallback: {video_file}")
                        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)  # Reset to beginning
                        return True
                    else:
                        self.cap.release()
                        self.cap = None
            except Exception as e:
                logger.error(f"Camera {self.camera_id}: Error with fallback {video_file}: {e}")
                if self.cap:
                    self.cap.release()
                    self.cap = None
        
        logger.error(f"Camera {self.camera_id}: All fallback options failed")
        return False

    def cleanup(self):
        if self.cap:
            try:
                self.cap.release()
            except:
                pass
            self.cap = None

    def get_frame(self):
        """Return the most recent buffered frame if available, otherwise last encoded frame.

        This prefers popping from the internal frame queue to smooth bursts and
        reduce jitter when the producer and consumer are not perfectly in sync.
        """
        self.touch()
        # Prefer a queued frame if available
        try:
            frame = self.frame_queue.get_nowait()
            return frame
        except queue.Empty:
            # Fall back to the last known frame
            with self.lock:
                return self.frame

    def touch(self):
        self.last_access = time.time()

    def stop(self):
        self.running = False
        # Save learned activity patterns before stopping
        self.save_activity_patterns()
        self.cleanup()

    def angle_between(self, a, b, c):
        # Calculate angle at point b given three points a, b, c
        import math
        ba = [a[0] - b[0], a[1] - b[1]]
        bc = [c[0] - b[0], c[1] - b[1]]
        dot = ba[0]*bc[0] + ba[1]*bc[1]
        mag_ba = math.sqrt(ba[0]**2 + ba[1]**2)
        mag_bc = math.sqrt(bc[0]**2 + bc[1]**2)
        if mag_ba * mag_bc == 0:
            return 0
        cos_angle = dot / (mag_ba * mag_bc)
        angle = math.acos(max(min(cos_angle, 1), -1))
        return math.degrees(angle)

    def load_activity_patterns(self):
        """Load and analyze past activity sessions to improve recognition accuracy"""
        try:
            import json
            patterns_file = f"app/static/activity_patterns_camera_{self.camera_id}.json"
            
            if os.path.exists(patterns_file):
                with open(patterns_file, 'r') as f:
                    self.activity_sessions = json.load(f)
                logger.info(f"Loaded activity patterns for camera {self.camera_id}")
            else:
                self.activity_sessions = {
                    'sitting_patterns': [],
                    'standing_patterns': [],
                    'walking_patterns': [],
                    'confidence_adjustments': {}
                }
        except Exception as e:
            logger.error(f"Error loading activity patterns: {e}")
            self.activity_sessions = {}

    def save_activity_patterns(self):
        """Save learned activity patterns for future sessions"""
        try:
            import json
            patterns_file = f"app/static/activity_patterns_camera_{self.camera_id}.json"
            os.makedirs(os.path.dirname(patterns_file), exist_ok=True)
            
            with open(patterns_file, 'w') as f:
                json.dump(self.activity_sessions, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving activity patterns: {e}")

    def learn_from_detection(self, activity, keypoints, confidence):
        """Learn from successful detections to improve future accuracy"""
        if confidence >= 0.8 and activity != "Unknown – need more data":
            pattern_key = f"{activity.lower()}_patterns"
            if pattern_key in self.activity_sessions:
                # Store simplified keypoint patterns (just key measurements)
                pattern = {
                    'timestamp': time.time(),
                    'confidence': confidence,
                    'key_angles': self.extract_key_measurements(keypoints)
                }
                self.activity_sessions[pattern_key].append(pattern)
                
                # Keep only recent patterns (last 100)
                if len(self.activity_sessions[pattern_key]) > 100:
                    self.activity_sessions[pattern_key] = self.activity_sessions[pattern_key][-100:]

    def extract_key_measurements(self, keypoints):
        """Extract key measurements from keypoints for pattern learning"""
        try:
            left_hip = keypoints[mp.solutions.pose.PoseLandmark.LEFT_HIP.value]
            right_hip = keypoints[mp.solutions.pose.PoseLandmark.RIGHT_HIP.value]
            left_knee = keypoints[mp.solutions.pose.PoseLandmark.LEFT_KNEE.value]
            right_knee = keypoints[mp.solutions.pose.PoseLandmark.RIGHT_KNEE.value]
            left_ankle = keypoints[mp.solutions.pose.PoseLandmark.LEFT_ANKLE.value]
            right_ankle = keypoints[mp.solutions.pose.PoseLandmark.RIGHT_ANKLE.value]
            
            return {
                'left_knee_angle': self.angle_between(left_hip, left_knee, left_ankle),
                'right_knee_angle': self.angle_between(right_hip, right_knee, right_ankle),
                'hip_knee_distance': abs(left_hip[1] - left_knee[1]),
                'knee_ankle_distance': abs(left_knee[1] - left_ankle[1])
            }
        except Exception:
            return {}

    def calculate_velocity(self, current_keypoints):
        """Calculate velocity of keypoints between frames"""
        if self.previous_keypoints is None:
            self.previous_keypoints = current_keypoints
            return 0.0
        
        total_velocity = 0.0
        for i, (curr, prev) in enumerate(zip(current_keypoints, self.previous_keypoints)):
            dx = curr[0] - prev[0]
            dy = curr[1] - prev[1]
            velocity = np.sqrt(dx**2 + dy**2)
            total_velocity += velocity
        
            logger.info(f"OpenCV build info: {cv2.getBuildInformation()}")
        self.previous_keypoints = current_keypoints
        avg_velocity = total_velocity / len(current_keypoints)
        
        # Store velocity history for analysis
        self.velocity_history.append(avg_velocity)
        # Removed unexpected indent
        
        return avg_velocity

    def detect_face_activity(self, keypoints):
        """Detect facial activities like smiling"""
        try:
            left_mouth = keypoints[mp.solutions.pose.PoseLandmark.MOUTH_LEFT.value]
            right_mouth = keypoints[mp.solutions.pose.PoseLandmark.MOUTH_RIGHT.value]
            
            # Simple smile detection based on mouth corner positions
            mouth_width = abs(left_mouth[0] - right_mouth[0])
            if mouth_width > 0.05:  # Threshold for smile detection
                return 'Smiling'
        except:
            pass
        return None

    def recognize_activity(self, keypoints, landmarks_confidence=None):
        try:
            if not MEDIAPIPE_AVAILABLE or not mp:
                logger.error("MediaPipe not available for activity recognition.")
                return "MediaPipe not available", 0.0
            if not keypoints or len(keypoints) < 33:
                logger.error("Insufficient keypoints for activity recognition.")
                return "Insufficient keypoints", 0.0
            # Extract key body parts using direct indices
            nose = keypoints[0]
            left_shoulder = keypoints[11]
            right_shoulder = keypoints[12]
            left_wrist = keypoints[15]
            right_wrist = keypoints[16]
            left_hip = keypoints[23]
            right_hip = keypoints[24]
            left_knee = keypoints[25]
            right_knee = keypoints[26]
            # Simple activity detection based on body position
            shoulder_y = (left_shoulder[1] + right_shoulder[1]) / 2
            hip_y = (left_hip[1] + right_hip[1]) / 2
            knee_y = (left_knee[1] + right_knee[1]) / 2
            wrist_y = (left_wrist[1] + right_wrist[1]) / 2
            torso_height = hip_y - shoulder_y
            # Simple activity classification
            if torso_height < 0.1:
                logger.info("Activity detected: Lying Down")
                return "Lying Down", 0.8
            elif wrist_y < shoulder_y - 0.05:
                logger.info("Activity detected: Waving/Hands Up")
                return "Waving/Hands Up", 0.8
            elif knee_y > hip_y + 0.15:
                logger.info("Activity detected: Sitting")
                return "Sitting", 0.8
            elif abs(knee_y - hip_y) < 0.1:
                logger.info("Activity detected: Standing")
                return "Standing", 0.8
            else:
                logger.info("Activity detected: Moving")
                return "Moving", 0.7
        except Exception as e:
            logger.error(f"Error in activity recognition: {e}")
            return "Recognition Error", 0.0

    def process_motion_detection(self, frame):
        """Intelligent motion detection focused on human activity and meaningful motion"""
        try:
            current_time = time.time()
            height, width = frame.shape[:2]
            
            # Convert to different color spaces for better analysis
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            
            # Apply Region of Interest if specified and ensure fg_mask is always defined
            roi_mask = None
            fg_mask = np.zeros((height, width), dtype=np.uint8)
            try:
                # Initialize background subtractor if missing
                if self.bg_subtractor is None:
                    try:
                        self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(history=500, detectShadows=True)
                        logger.info(f"Camera {self.camera_id}: Initialized background subtractor")
                    except Exception:
                        self.bg_subtractor = None

                current_brightness = np.mean(gray)
                if hasattr(self, 'prev_brightness'):
                    brightness_change = abs(current_brightness - self.prev_brightness)
                    if brightness_change > 10:
                        # Use debug level for lighting changes to avoid noise
                        logger.debug(f"Camera {self.camera_id}: Skipping frame due to lighting change (Δ={brightness_change})")
                        self.prev_brightness = current_brightness
                        return
                self.prev_brightness = current_brightness

                # Compute foreground mask if possible
                if self.bg_subtractor is not None:
                    fg_mask = self.bg_subtractor.apply(frame)
                    _, fg_mask = cv2.threshold(fg_mask, 240, 255, cv2.THRESH_BINARY)
                else:
                    # fallback: use simple frame differencing if no bg_subtractor
                    if not hasattr(self, 'prev_gray'):
                        self.prev_gray = gray.copy()
                        return
                    frame_diff = cv2.absdiff(self.prev_gray, gray)
                    _, fg_mask = cv2.threshold(frame_diff, 20, 255, cv2.THRESH_BINARY)
                    self.prev_gray = gray.copy()

                # Apply ROI if provided
                if self.motion_roi:
                    roi_mask = np.zeros((height, width), dtype=np.uint8)
                    cv2.rectangle(roi_mask, (self.motion_roi[0], self.motion_roi[1]), (self.motion_roi[2], self.motion_roi[3]), 255, -1)
                    fg_mask = cv2.bitwise_and(fg_mask, roi_mask)

                # Quick movement filter using temporal differencing
                if not hasattr(self, 'prev_gray'):
                    self.prev_gray = gray.copy()
                frame_diff = cv2.absdiff(self.prev_gray, gray)
                _, frame_diff = cv2.threshold(frame_diff, 20, 255, cv2.THRESH_BINARY)
                movement_pixels = cv2.countNonZero(frame_diff)
                total_pixels = gray.shape[0] * gray.shape[1]
                movement_ratio = movement_pixels / total_pixels
                if movement_ratio < 0.001:
                    # Too small movement — debug level
                    logger.debug(f"Camera {self.camera_id}: No significant movement detected (ratio={movement_ratio})")
                    self.prev_gray = gray.copy()
                    return
                self.prev_gray = gray.copy()

                kernel_size = 7
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
                fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel, iterations=3)
                fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, kernel, iterations=2)
                fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel, iterations=1)
                fg_mask = cv2.GaussianBlur(fg_mask, (9, 9), 0)
                _, fg_mask = cv2.threshold(fg_mask, 200, 255, cv2.THRESH_BINARY)
                contours, _ = cv2.findContours(fg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                # Only log contour counts when they change to reduce log noise; use debug for routine counts
                current_contour_count = len(contours)
                if not hasattr(self, '_last_contour_count') or self._last_contour_count != current_contour_count:
                    logger.debug(f"Camera {self.camera_id}: Motion detection found {current_contour_count} contours")
                self._last_contour_count = current_contour_count
            except Exception as e:
                logger.error(f"Camera {self.camera_id}: Error in motion detection: {e}")
                # On error, avoid using an undefined fg_mask
                contours = []
            
            motion_areas = []
            significant_motion = False
            total_motion_area = 0
            motion_type = "UNKNOWN"
            human_like_motion = False
            
            # 5. ENHANCED CONTOUR ANALYSIS FOR HUMAN-LIKE MOTION
            for contour in contours:
                area = cv2.contourArea(contour)
                if area < 500:  # Increased minimum area to filter out small noise
                    continue
                    
                x, y, w, h = cv2.boundingRect(contour)
                
                # Calculate motion characteristics
                aspect_ratio = float(w) / h if h > 0 else 0
                extent = float(area) / (w * h) if w * h > 0 else 0
                
                # Enhanced human-like motion detection criteria - MUCH MORE RESTRICTIVE
                is_human_like = False
                motion_classification = "NOISE"
                
                # 5.1 PERSON WALKING/MOVING DETECTION - Very strict criteria
                # Must be large enough to be a person and have human-like proportions
                if (0.4 <= aspect_ratio <= 2.0 and  # More restrictive aspect ratio
                    area > 2000 and  # Much larger minimum size for person
                    area < 50000 and  # Maximum size to avoid false detections
                    extent > 0.4 and  # Good fill ratio (solid object)
                    h > 60 and w > 30):  # Minimum human dimensions
                    
                    # Additional check: motion should be in reasonable location
                    # (not at very edges which are often false detections)
                    if 20 < x < width - 20 and 20 < y < height - 20:
                        is_human_like = True
                        motion_classification = "PERSON_MOVING"
                    
                # 5.2 HAND WAVING DETECTION - More restrictive
                # Must be smaller, in upper portion, and have rapid movement characteristics
                elif (400 < area < 1500 and  # Hand-like size range
                      y < height * 0.6 and  # Upper 60% of frame
                      (aspect_ratio > 2.5 or aspect_ratio < 0.4) and  # Very elongated
                      extent > 0.3):  # Reasonable fill
                    
                    # Check if it's actually moving (not static)
                    is_human_like = True
                    motion_classification = "HAND_GESTURE"
                    
                # 5.3 FACE/HEAD MOVEMENT DETECTION - Very strict
                # Must be in upper portion and have face-like characteristics
                elif (300 < area < 1200 and  # Head-like size
                      0.6 <= aspect_ratio <= 1.8 and  # Nearly square/oval
                      y < height * 0.5 and  # Upper half only
                      extent > 0.5 and  # Very good fill ratio
                      20 < x < width - 20):  # Not at edges
                    
                    is_human_like = True
                    motion_classification = "HEAD_MOVEMENT"
                
                # Remove the LARGE_OBJECT detection as it causes too many false positives
                
                # Only consider human-like motions as significant
                if is_human_like:
                    significant_motion = True
                    human_like_motion = True
                    total_motion_area += area
                    motion_type = motion_classification
                    motion_areas.append({
                        'x': x, 'y': y, 'w': w, 'h': h, 
                        'area': area, 'aspect_ratio': aspect_ratio, 
                        'extent': extent, 'type': motion_classification,
                        'is_human_like': True
                    })
                    # Removed drawing rectangles and classification text to keep stream clean
            # 6. HUMAN-LIKE MOTION STABILITY CHECK
            if significant_motion and human_like_motion:
                self.consecutive_motion_frames += 1
                if self.motion_start_time is None:
                    self.motion_start_time = current_time
            else:
                self.consecutive_motion_frames = 0
                if self.consecutive_motion_frames == 0:
                    self.motion_start_time = None
            
            # Adaptive stability threshold based on motion type - INCREASED FOR STRICTER DETECTION
            current_stability_threshold = self.motion_stability_threshold * 2  # Double the stability requirement
            # Hand gestures need less stability time but still more than before
            if motion_type == "HAND_GESTURE":
                current_stability_threshold = max(5, self.motion_stability_threshold)
            # Large objects need much more stability (reduce false positives)
            elif motion_type == "PERSON_MOVING":
                current_stability_threshold = self.motion_stability_threshold * 3  # Triple for person detection
            
            # Check if motion is stable
            stable_motion = (self.consecutive_motion_frames >= current_stability_threshold and 
                           significant_motion and human_like_motion)
            
            # Check cooldown period
            can_trigger_alert = (current_time - self.last_significant_motion) > self.motion_cooldown
            
            # Enhanced criteria for motion alerts focusing on human activity
            motion_duration = current_time - self.motion_start_time if self.motion_start_time else 0
            
            # Different criteria based on motion type - MUCH MORE RESTRICTIVE
            min_area_threshold = self.motion_threshold * 3  # Triple the base threshold
            if motion_type == "HAND_GESTURE":
                min_area_threshold = self.motion_threshold * 1.5  # Still higher for hand gestures
            elif motion_type == "HEAD_MOVEMENT":
                min_area_threshold = self.motion_threshold * 2  # Double for head movement
            elif motion_type == "PERSON_MOVING":
                min_area_threshold = self.motion_threshold * 4  # Quadruple for full person
            
            # Additional requirement: must have sustained motion for longer duration
            min_duration = self.motion_min_duration * 2  # Double the minimum duration
            
            is_significant_motion = (
                stable_motion and 
                can_trigger_alert and 
                total_motion_area > min_area_threshold and
                motion_duration >= min_duration and
                human_like_motion and  # Only trigger for human-like motion
                len(motion_areas) <= 3  # Limit to maximum 3 motion areas to avoid noise
            )
            
            # Update motion status and create events
            if is_significant_motion:
                self.motion_detected = True
                self.last_significant_motion = current_time
                
                # Create comprehensive motion event with human activity focus
                motion_event = {
                    'timestamp': current_time,
                    'areas': motion_areas,
                    'total_area': total_motion_area,
                    'duration': motion_duration,
                    'frame_count': self.consecutive_motion_frames,
                    'significant': True,
                    'alert_triggered': True,
                    'motion_type': motion_type,
                    'human_like': human_like_motion,
                    'sensitivity': self.motion_sensitivity,
                    'detection_type': 'human_activity'
                }
                self.motion_events.append(motion_event)
                
                # Save enhanced motion snapshot
                self.save_motion_snapshot(frame, motion_event)
                
                # Enhanced logging with motion type information
                logger.warning(f"Camera {self.camera_id}: HUMAN MOTION DETECTED ({motion_type})! "
                             f"Areas: {len(motion_areas)}, Total Area: {total_motion_area:.0f}, "
                             f"Duration: {motion_duration:.1f}s, Sensitivity: {self.motion_sensitivity}")
                
            elif not stable_motion and self.motion_detected:
                # Motion ended
                self.motion_detected = False
                logger.info(f"Camera {self.camera_id}: Motion detection ended")
            
            # Store motion history for pattern analysis
            self.motion_history.append({
                'timestamp': current_time,
                'motion_count': len(motion_areas),
                'total_area': total_motion_area,
                'human_like': human_like_motion,
                'motion_type': motion_type
            })
            
            # Keep motion history for last 5 minutes
            cutoff_time = current_time - 300
            self.motion_history = [h for h in self.motion_history if h['timestamp'] > cutoff_time]
            
            # Keep only last 2 hours of events (increased from 30 minutes)
            cutoff_time = current_time - 7200
            self.motion_events = [
                event for event in self.motion_events 
                if event['timestamp'] > cutoff_time
            ]
            
            # Store motion data for API access (no overlay on video)
            # Frontend will fetch this data separately for notifications
                
        except Exception as e:
            logger.error(f"Camera {self.camera_id}: Error in motion detection: {e}")
            self.motion_detected = False

    def save_motion_snapshot(self, frame, motion_event):
        """Save a snapshot when significant motion is detected with activity information"""
        try:
            import os
            from .models import MotionAlert
            from . import db
            from datetime import datetime
            
            snapshot_dir = "app/static/motion_snapshots"
            os.makedirs(snapshot_dir, exist_ok=True)
            
            timestamp_str = time.strftime("%Y%m%d_%H%M%S", time.localtime(motion_event['timestamp']))
            filename = f"camera_{self.camera_id}_motion_{timestamp_str}.jpg"
            filepath = os.path.join(snapshot_dir, filename)
            
            # Include activity information in motion event
            motion_event['activity'] = getattr(self, 'activity_label', 'Unknown')
            
            # Add timestamp and motion info to the frame
            info_frame = frame.copy()
            cv2.putText(info_frame, f"Motion Detected: {timestamp_str}", (10, 150), 
                       cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
            cv2.putText(info_frame, f"Areas: {len(motion_event['areas'])}, Total: {motion_event['total_area']:.0f}", 
                       (10, 180), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
            cv2.putText(info_frame, f"Type: {motion_event.get('motion_type', 'Unknown')}", 
                       (10, 210), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
            
            # Save the snapshot
            cv2.imwrite(filepath, info_frame)
            motion_event['snapshot'] = filename
            
            # Save to database
            try:
                if self.app:
                    with self.app.app_context():
                        motion_alert = MotionAlert(
                            camera_id=self.camera_id,
                            timestamp=datetime.fromtimestamp(motion_event['timestamp']),
                            snapshot_path=f"motion_snapshots/{filename}",
                            motion_level=motion_event.get('total_area', 0) / 10000,  # Convert to percentage
                            is_read=False
                        )
                        db.session.add(motion_alert)
                        db.session.commit()
                        motion_event['alert_id'] = motion_alert.id
                        logger.info(f"Camera {self.camera_id}: Motion alert saved to database with ID {motion_alert.id}")
                else:
                    logger.warning(f"Camera {self.camera_id}: No app context available for database save")
            except Exception as db_error:
                logger.error(f"Camera {self.camera_id}: Error saving to database: {db_error}")
                # Continue without database save if there's an error
            
            logger.info(f"Camera {self.camera_id}: Motion snapshot saved: {filename}")
            
        except Exception as e:
            logger.error(f"Camera {self.camera_id}: Error saving motion snapshot: {e}")

    def get_motion_status(self):
        """Get current motion detection status with enhanced information"""
        recent_significant_events = [
            event for event in self.motion_events 
            if event.get('significant', False)
        ]
        
        return {
            'motion_detected': self.motion_detected,
            'recent_events_count': len(self.motion_events),
            'significant_events_count': len(recent_significant_events),
            'last_motion_time': self.motion_events[-1]['timestamp'] if self.motion_events else None,
            'last_significant_motion': self.last_significant_motion if self.last_significant_motion > 0 else None,
            'motion_threshold': self.motion_threshold,
            'detection_enabled': self.enable_motion_detection,
            'consecutive_frames': self.consecutive_motion_frames,
            'stability_threshold': self.motion_stability_threshold,
            'cooldown_remaining': max(0, self.motion_cooldown - (time.time() - self.last_significant_motion)) if self.last_significant_motion > 0 else 0,
            'latest_snapshot': self.motion_events[-1].get('snapshot') if self.motion_events and self.motion_events[-1].get('snapshot') else None
        }

    def set_motion_threshold(self, threshold):
        """Update motion detection threshold"""
        self.motion_threshold = threshold
        logger.info(f"Camera {self.camera_id}: Motion threshold updated to {threshold}")

    def toggle_motion_detection(self, enable=None):
        """Enable or disable motion detection with enhanced initialization"""
        if enable is None:
            self.enable_motion_detection = not self.enable_motion_detection
        else:
            self.enable_motion_detection = enable
            
        if self.enable_motion_detection and self.bg_subtractor is None:
            # Initialize based on current sensitivity
            if self.motion_sensitivity == 'high':
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=300, varThreshold=16, detectShadows=True
                )
            elif self.motion_sensitivity == 'medium':
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=500, varThreshold=32, detectShadows=True
                )
            else:  # low
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=1000, varThreshold=64, detectShadows=True
                )
        elif not self.enable_motion_detection:
            self.bg_subtractor = None
            
        logger.info(f"Camera {self.camera_id}: Motion detection {'enabled' if self.enable_motion_detection else 'disabled'} "
                   f"(sensitivity: {self.motion_sensitivity})")
        return self.enable_motion_detection

    def set_motion_sensitivity(self, sensitivity):
        """Update motion detection sensitivity and reinitialize background subtractor"""
        old_sensitivity = self.motion_sensitivity
        self.motion_sensitivity = sensitivity
        
        # Update thresholds based on new sensitivity
        if sensitivity == 'high':
            self.motion_threshold = 500
            self.motion_stability_threshold = 3
            self.motion_min_duration = 0.5
            self.motion_cooldown = 5
            self.motion_area_threshold = 1
        elif sensitivity == 'medium':
            self.motion_threshold = 1500
            self.motion_stability_threshold = 8
            self.motion_min_duration = 1.5
            self.motion_cooldown = 10
            self.motion_area_threshold = 2
        else:  # low
            self.motion_threshold = 3000
            self.motion_stability_threshold = 15
            self.motion_min_duration = 2.5
            self.motion_cooldown = 20
            self.motion_area_threshold = 3
        
        # Reinitialize background subtractor if motion detection is enabled
        if self.enable_motion_detection:
            if sensitivity == 'high':
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=300, varThreshold=16, detectShadows=True
                )
            elif sensitivity == 'medium':
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=500, varThreshold=32, detectShadows=True
                )
            else:  # low
                self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
                    history=1000, varThreshold=64, detectShadows=True
                )
        
        logger.info(f"Camera {self.camera_id}: Motion sensitivity changed from {old_sensitivity} to {sensitivity}")
        return True


# Standalone connect_stream function for use in routes/stream.py
def connect_stream(camera_url):
    """Enhanced stream connection with proper error handling"""
    try:
        # Validate and fix URL first
        camera_url = validate_stream_url(camera_url)
        logger.info(f"[connect_stream] Connecting to: {camera_url}")
        
        # Use FFMPEG backend for ESP32 and HTTP streams
        if is_esp32_stream(camera_url) or camera_url.startswith('http'):
            logger.info(f"[connect_stream] Using FFMPEG backend for HTTP/ESP32 stream")
            cap = cv2.VideoCapture(camera_url, cv2.CAP_FFMPEG)
        elif camera_url.startswith('rtsp://'):
            logger.info(f"[connect_stream] Using FFMPEG backend for RTSP stream")
            cap = cv2.VideoCapture(camera_url, cv2.CAP_FFMPEG)
        else:
            logger.info(f"[connect_stream] Using default backend")
            cap = cv2.VideoCapture(camera_url)
            
        # Set important properties
        if cap:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # Reduce latency
            cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000)  # 10 second timeout
            cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)   # 5 second read timeout
            
            # ESP32 specific settings
            if is_esp32_stream(camera_url):
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc('M', 'J', 'P', 'G'))
                cap.set(cv2.CAP_PROP_FPS, 20)  # Limit FPS for ESP32
        
        logger.info(f"[connect_stream] Connection status: {cap.isOpened()}")
        return cap
        
    except Exception as e:
        logger.error(f"[connect_stream] Error connecting to {camera_url}: {e}")
        return cv2.VideoCapture()  # Return empty capture object
