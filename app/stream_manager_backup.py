import threading
import time
import cv2
import logging
import queue
import concurrent.futures
imporclass StreamWorker(threading.Thread):
    def __init__(self, stream_url, camera_id, stream_type='rtsp', camera_config=None, enable_motion_detection=True):
        super().__init__()
        self.stream_url = stream_url
        self.camera_id = camera_id
        self.stream_type = stream_type
        self.camera_config = camera_config or {}
        self.last_access = time.time()
        self.frame = None
        self.running = True
        self.lock = threading.Lock()
        self.cap = None
        self.daemon = True  # Dies when main thread dies
        self.connection_timeout = 15  # seconds
        self.frame_queue = queue.Queue(maxsize=2)  # Limit queue size
        
        # Motion detection properties
        self.enable_motion_detection = enable_motion_detection
        self.motion_detected = False
        self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(
            history=100, 
            varThreshold=40, 
            detectShadows=True
        ) if enable_motion_detection else None
        self.motion_min_area = 500  # Minimum area for motion to be considered
        self.motion_events = []  # Store motion events with timestampsm urllib.parse import urlparse
import os

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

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
    def __init__(self):
        self.streams = {}  # camera_id: StreamWorker
        self.connection_pool = concurrent.futures.ThreadPoolExecutor(max_workers=10)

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
            self.streams[camera_id] = StreamWorker(stream_url, camera_id, stream_type, camera_config)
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
                return {
                    'active': True,
                    'has_frame': stream.get_frame() is not None,
                    'last_access': stream.last_access,
                    'stream_type': stream.stream_type
                }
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

stream_manager = StreamManager()


class StreamWorker(threading.Thread):
    def __init__(self, stream_url, camera_id, stream_type='rtsp', camera_config=None, enable_motion_detection=True):
        super().__init__()
        self.stream_url = stream_url
        self.camera_id = camera_id
        self.stream_type = stream_type
        self.camera_config = camera_config or {}
        self.last_access = time.time()
        self.frame = None
        self.running = True
        self.lock = threading.Lock()
        self.cap = None
        self.daemon = True  # Dies when main thread dies
        self.connection_timeout = 15  # seconds
        self.frame_queue = queue.Queue(maxsize=2)  # Limit queue size
        # Motion detection
        self.enable_motion_detection = enable_motion_detection
        self.motion_detected = False
        self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(history=100, varThreshold=40, detectShadows=True) if enable_motion_detection else None
        self.motion_min_area = 500  # Minimum area for motion to be considered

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
            self.try_fallback_video()
            if not self.cap or not self.cap.isOpened():
                return

        frame_count = 0
        consecutive_failures = 0
        last_frame_time = time.time()

        while self.running:
            try:
                if not self.cap or not self.cap.isOpened():
                    logger.warning(f"Camera {self.camera_id}: Video capture is not opened, attempting to reconnect...")
                    if not self.connect_with_timeout():
                        break

                success, frame = self.cap.read()
                current_time = time.time()

                if not success or frame is None:
                    consecutive_failures += 1
                    logger.warning(f"Camera {self.camera_id}: Failed to read frame {consecutive_failures} times")

                    # If we have too many consecutive failures or no frame for too long
                    if consecutive_failures >= 10 or (current_time - last_frame_time) > 30:
                        logger.error(f"Camera {self.camera_id}: Too many consecutive failures, trying fallback...")
                        self.cleanup()
                        self.try_fallback_video()
                        if not self.cap or not self.cap.isOpened():
                            break
                        consecutive_failures = 0
                        last_frame_time = current_time

                    time.sleep(0.1)
                    continue

                # Reset failure counter and update frame time on successful read
                consecutive_failures = 0
                last_frame_time = current_time
                frame_count += 1

                # Handle video file looping
                if frame_count > 0 and success and frame is not None:
                    total_frames = self.cap.get(cv2.CAP_PROP_FRAME_COUNT)
                    current_frame = self.cap.get(cv2.CAP_PROP_POS_FRAMES)
                    if total_frames > 0 and current_frame >= total_frames - 1:
                        logger.info(f"Camera {self.camera_id}: Video file ended, restarting from beginning")
                        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

                # Resize frame if it's too large (for performance)
                height, width = frame.shape[:2]
                if width > 1280:
                    scale = 1280 / width
                    new_width = int(width * scale)
                    new_height = int(height * scale)
                    frame = cv2.resize(frame, (new_width, new_height))

                # --- MOTION DETECTION ---
                motion_detected = False
                if self.enable_motion_detection and self.bg_subtractor is not None:
                    fg_mask = self.bg_subtractor.apply(frame)
                    # Remove shadows (value 127)
                    _, fg_mask = cv2.threshold(fg_mask, 200, 255, cv2.THRESH_BINARY)
                    contours, _ = cv2.findContours(fg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    for cnt in contours:
                        if cv2.contourArea(cnt) > self.motion_min_area:
                            motion_detected = True
                            x, y, w, h = cv2.boundingRect(cnt)
                            # Draw rectangle on frame
                            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 0, 255), 2)
                    self.motion_detected = motion_detected
                    # Optionally, draw a label
                    if motion_detected:
                        cv2.putText(frame, 'Motion Detected', (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (0,0,255), 2)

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
                if consecutive_failures >= 5:
                    break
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
                    # Get appropriate backend for stream type
                    backend = self.get_opencv_backend()
                    cap = cv2.VideoCapture(self.stream_url, backend)
                    
                    # Set buffer size and timeouts
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, self.connection_timeout * 1000)
                    cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000)  # Increased timeout
                    
                    # Stream type specific settings
                    if self.stream_type == 'rtsp':
                        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc('H', '2', '6', '4'))
                    elif self.stream_type == 'http':
                        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc('M', 'J', 'P', 'G'))
                    
                    # Wait a bit for connection to stabilize
                    time.sleep(1)
                    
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
        self.touch()
        with self.lock:
            return self.frame

    def touch(self):
        self.last_access = time.time()

    def stop(self):
        self.running = False
        self.cleanup()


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
