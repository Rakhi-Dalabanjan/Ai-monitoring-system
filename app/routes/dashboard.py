from flask import Blueprint, render_template, abort, jsonify
from flask_login import login_required, current_user
from flask import request, flash, redirect, url_for
from sqlalchemy.orm import joinedload
from ..models import Camera, Section, User
from .. import db
from werkzeug.security import generate_password_hash
import os

bp = Blueprint('dashboard', __name__)

@bp.route('/video_test')
def video_test():
    return render_template('video_test.html')

@bp.route('/admin')
@login_required
def admin_dashboard():
    if not current_user.is_admin:
        return "Unauthorized", 403

    total_cameras = Camera.query.count()
    total_sections = Section.query.count()
    total_users = User.query.filter_by(is_admin=False).count()

    # Eager load cameras for each section to avoid lazy loading issues
    sections = Section.query.options(joinedload(Section.cameras)).all()
    users = User.query.filter_by(is_admin=False).all()  # Get non-admin users for filter
    # Get unassigned cameras (cameras not in any section)
    assigned_camera_ids = [cam.id for sec in sections for cam in sec.cameras]
    unassigned_cameras = Camera.query.filter(~Camera.id.in_(assigned_camera_ids)).all()
    return render_template(
        "admin/dashboard.html",
        total_cameras=total_cameras,
        total_sections=total_sections,
        total_users=total_users,
        sections=sections,
        users=users,
        unassigned_cameras=unassigned_cameras
    )

@bp.route('/client_dashboard')
@login_required
def client_dashboard():
    if current_user.is_admin:
        return "Unauthorized", 403

    from app.models import User
    # Only sections assigned to the current user with cameras loaded
    sections = Section.query.filter(Section.users.any(id=current_user.id)).options(joinedload(Section.cameras)).all()
    
    # Debug: print what we're getting
    print(f"DEBUG: Found {len(sections)} sections for user {current_user.username}")
    for section in sections:
        print(f"DEBUG: Section '{section.name}' has {len(section.cameras)} cameras: {[c.name for c in section.cameras]}")
    
    # Calculate total cameras assigned to the user
    total_cameras = sum(len(section.cameras) for section in sections)
    print(f"DEBUG: Total cameras calculated: {total_cameras}")
    
    users = User.query.filter_by(is_admin=False).all()  # Get non-admin users for filter
    return render_template('client/dashboard.html', sections=sections, users=users, total_cameras=total_cameras)

@bp.route('/add_camera', methods=['GET', 'POST'])
@login_required
def add_camera():
    if not current_user.is_admin:
        return "Unauthorized", 403

    if request.method == 'POST':
        name = request.form['name']
        rtsp_url = request.form['rtsp_url']
        stream_type = request.form.get('stream_type', 'rtsp')

        if not name or not rtsp_url:
            flash('Camera name and stream URL are required!')
            return redirect(url_for('dashboard.add_camera'))

        # Create new camera and parse URL for embedded credentials
        new_camera = Camera(name=name, stream_type=stream_type)
        new_camera.set_from_complete_url(rtsp_url)
        
        db.session.add(new_camera)
        db.session.commit()

        flash(f'Camera "{name}" added successfully! Credentials automatically extracted.')
        return redirect(url_for('dashboard.view_cameras'))

    return render_template('admin/add_camera.html')

@bp.route('/add_section', methods=['GET', 'POST'])
@login_required
def add_section():
    if not current_user.is_admin:
        return "Unauthorized", 403

    # Get unassigned cameras (i.e., cameras not in any section)
    assigned_camera_ids = [cam.id for sec in Section.query.all() for cam in sec.cameras]
    cameras = Camera.query.filter(~Camera.id.in_(assigned_camera_ids)).all()

    if request.method == 'POST':
        name = request.form['name']
        selected_camera_ids = request.form.getlist('camera_ids')
        selected_cameras = Camera.query.filter(Camera.id.in_(selected_camera_ids)).all()

        section = Section(name=name, cameras=selected_cameras)
        db.session.add(section)
        db.session.commit()

        flash('Section added successfully!')
        return redirect(url_for('dashboard.add_section'))

    return render_template('admin/add_section.html', cameras=cameras)


@bp.route('/assign_section', methods=['GET', 'POST'])
@login_required
def assign_section():
    if not current_user.is_admin:
        return "Unauthorized", 403

    users = User.query.filter_by(is_admin=False).all()
    sections = Section.query.all()

    if request.method == 'POST':
        user_id = request.form['user_id']
        section_ids = request.form.getlist('section_ids')

        user = User.query.get(user_id)
        # Only assign selected sections to the user
        user.sections = Section.query.filter(Section.id.in_(section_ids)).all()

        db.session.commit()

        flash('Sections assigned successfully!')
        return redirect(url_for('dashboard.assign_section'))

    return render_template('admin/assign_section.html', users=users, sections=sections)

@bp.route('/cameras')
@login_required
def view_cameras():
    if not current_user.is_admin:
        return "Unauthorized", 403

    cameras = Camera.query.all()
    return render_template('admin/view_cameras.html', cameras=cameras)

@bp.route('/sections')
@login_required
def view_sections():
    if not current_user.is_admin:
        return "Unauthorized", 403

    sections = Section.query.all()
    return render_template('admin/view_sections.html', sections=sections)

@bp.route('/assignments')
@login_required
def view_assignments():
    if not current_user.is_admin:
        return "Unauthorized", 403

    users = User.query.filter_by(is_admin=False).all()
    return render_template('admin/view_assignments.html', users=users)

@bp.route('/edit_camera/<int:cam_id>', methods=['GET', 'POST'])
def edit_camera(cam_id):
    camera = Camera.query.get_or_404(cam_id)
    if request.method == 'POST':
        camera.name = request.form['name']
        camera.rtsp_url = request.form['rtsp_url']
        camera.stream_type = request.form.get('stream_type', 'rtsp')
        db.session.commit()
        flash('Camera updated successfully')
        return redirect(url_for('dashboard.view_cameras'))
    return render_template('admin/edit_camera.html', camera=camera)

@bp.route('/delete_camera/<int:cam_id>')
def delete_camera(cam_id):
    camera = Camera.query.get_or_404(cam_id)
    db.session.delete(camera)
    db.session.commit()
    flash('Camera deleted')
    return redirect(url_for('dashboard.view_cameras'))

@bp.route('/edit_section/<int:section_id>', methods=['GET', 'POST'])
@login_required
def edit_section(section_id):
    if not current_user.is_admin:
        return "Unauthorized", 403

    section = Section.query.get_or_404(section_id)

    # Get unassigned cameras + already assigned to this section
    all_cameras = Camera.query.all()
    assigned_camera_ids = [
        cam.id for sec in Section.query.all() if sec.id != section.id for cam in sec.cameras
    ]
    available_cameras = [cam for cam in all_cameras if cam.id not in assigned_camera_ids or cam in section.cameras]

    if request.method == 'POST':
        section.name = request.form['name']
        selected_camera_ids = request.form.getlist('camera_ids')
        section.cameras = Camera.query.filter(Camera.id.in_(selected_camera_ids)).all()

        db.session.commit()
        flash('Section updated successfully!')
        return redirect(url_for('dashboard.view_sections'))

    return render_template('admin/edit_section.html', section=section, cameras=available_cameras)


@bp.route('/delete_section/<int:section_id>')
def delete_section(section_id):
    section = Section.query.get_or_404(section_id)
    db.session.delete(section)
    db.session.commit()
    flash('Section deleted')
    return redirect(url_for('dashboard.view_sections'))

@bp.route('/admin_streams')
@login_required
def admin_streams():
    if not current_user.is_admin:
        return "Unauthorized", 403

    from app.models import Section, User
    sections = Section.query.all()
    users = User.query.filter_by(is_admin=False).all()  # Get non-admin users only
    
    # Get unassigned cameras (cameras not in any section)
    assigned_camera_ids = [cam.id for sec in sections for cam in sec.cameras]
    unassigned_cameras = Camera.query.filter(~Camera.id.in_(assigned_camera_ids)).all()
    
    return render_template('admin/stream_all.html', sections=sections, users=users, unassigned_cameras=unassigned_cameras)

@bp.route('/client_streams')
@login_required
def client_streams():
    if current_user.is_admin:
        return "Unauthorized", 403

    from app.models import User
    # Use proper query to load cameras for sections assigned to current user
    sections = Section.query.filter(Section.users.any(id=current_user.id)).options(joinedload(Section.cameras)).all()
    users = User.query.filter_by(is_admin=False).all()  # Get non-admin users for filter
    return render_template('client/stream_client.html', sections=sections, users=users)

@bp.route('/add_user', methods=['GET', 'POST'])
@login_required
def add_user():
    if not current_user.is_admin:
        return "Unauthorized", 403

    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        password = request.form['password']
        is_admin = request.form.get('is_admin') == 'true'

        existing = User.query.filter_by(email=email).first()
        if existing:
            flash('Email already exists')
            return redirect(url_for('dashboard.add_user'))

        new_user = User(
            username=username,
            email=email,
            password=generate_password_hash(password),
            is_admin=is_admin
        )
        db.session.add(new_user)
        db.session.commit()

        flash('User added successfully!')
        return redirect(url_for('dashboard.view_users'))

    return render_template('admin/add_user.html')

@bp.route('/view_users')
@login_required
def view_users():
    if not current_user.is_admin:
        return "Unauthorized", 403
    
    users = User.query.all()
    return render_template('admin/view_users.html', users=users)

@bp.route('/edit_user/<int:user_id>', methods=['GET', 'POST'])
@login_required
def edit_user(user_id):
    if not current_user.is_admin:
        return "Unauthorized", 403

    user = User.query.get_or_404(user_id)
    
    if request.method == 'POST':
        user.username = request.form['username']
        user.email = request.form['email']
        if request.form.get('password'):
            user.password = generate_password_hash(request.form['password'])
        user.is_admin = request.form.get('is_admin') == 'on'
        
        db.session.commit()
        flash('User updated successfully!')
        return redirect(url_for('dashboard.view_users'))
        
    return render_template('admin/edit_user.html', user=user)

@bp.route('/delete_user/<int:user_id>')
@login_required
def delete_user(user_id):
    if not current_user.is_admin:
        return "Unauthorized", 403
        
    user = User.query.get_or_404(user_id)
    if user == current_user:
        flash('Cannot delete your own account')
        return redirect(url_for('dashboard.view_users'))
        
    db.session.delete(user)
    db.session.commit()
    flash('User deleted successfully')
    return redirect(url_for('dashboard.view_users'))

@bp.route('/motion_alerts')
@login_required
def motion_alerts():
    """Motion alerts page for viewing all motion detection events"""
    # Get all cameras the user has access to
    if current_user.is_admin:
        cameras = Camera.query.all()
        # Admins get the basic admin template
        return render_template('admin/motion_alerts.html', cameras=cameras)
    else:
        # For non-admin users (clients), get cameras from their assigned sections
        user_sections = current_user.sections
        cameras = []
        for section in user_sections:
            cameras.extend(section.cameras)
        # Clients get the full motion alerts page
        return render_template('client/motion_alerts.html', cameras=cameras)


@bp.route('/api/cameras')
@login_required
def api_cameras():
    """Get cameras accessible to the current user"""
    try:
        if current_user.is_admin:
            cameras = Camera.query.all()
        else:
            # For non-admin users, get cameras from their assigned sections
            user_sections = current_user.sections
            cameras = []
            for section in user_sections:
                cameras.extend(section.cameras)
        
        camera_list = []
        for camera in cameras:
            camera_list.append({
                'id': camera.id,
                'name': camera.name,
                'location': getattr(camera, 'location', ''),
                'status': 'active' if camera.is_active else 'inactive'
            })
        
        return jsonify(camera_list)
    
    except Exception as e:
        print(f"Error in api_cameras: {e}")
        return jsonify({"error": "Failed to load cameras"}), 500


@bp.route('/api/motion_alerts')
@login_required
def api_motion_alerts():
    """Get motion alerts with filtering and pagination"""
    try:
        from ..models import MotionAlert
        from datetime import datetime, timedelta
        
        # Get query parameters
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 20))
        camera_id = request.args.get('camera_id')
        severity = request.args.get('severity')
        date_filter = request.args.get('date_filter')
        show_read = request.args.get('show_read', 'false').lower() == 'true'
        read_only = request.args.get('read_only', 'false').lower() == 'true'
        
        # Base query - filter by read status
        query = MotionAlert.query
        if read_only:
            query = query.filter(MotionAlert.is_read == True)
        elif not show_read:
            query = query.filter(MotionAlert.is_read == False)
        
        # Filter by camera access
        if current_user.is_admin:
            if camera_id:
                query = query.filter(MotionAlert.camera_id == camera_id)
        else:
            # For non-admin users, filter by accessible cameras
            user_sections = current_user.sections
            accessible_camera_ids = []
            for section in user_sections:
                for camera in section.cameras:
                    accessible_camera_ids.append(camera.id)
            
            if accessible_camera_ids:
                if camera_id and int(camera_id) in accessible_camera_ids:
                    query = query.filter(MotionAlert.camera_id == camera_id)
                else:
                    query = query.filter(MotionAlert.camera_id.in_(accessible_camera_ids))
            else:
                return jsonify({"alerts": [], "total_pages": 0, "current_page": 1, "total_alerts": 0})
        
        # Filter by date
        if date_filter:
            now = datetime.utcnow()
            if date_filter == 'today':
                start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
                query = query.filter(MotionAlert.timestamp >= start_date)
            elif date_filter == 'week':
                start_date = now - timedelta(days=7)
                query = query.filter(MotionAlert.timestamp >= start_date)
            elif date_filter == 'month':
                start_date = now - timedelta(days=30)
                query = query.filter(MotionAlert.timestamp >= start_date)
        
        # Filter by severity (based on motion level)
        if severity:
            if severity == 'high':
                query = query.filter(MotionAlert.motion_level >= 70)
            elif severity == 'medium':
                query = query.filter(MotionAlert.motion_level.between(30, 70))
            elif severity == 'low':
                query = query.filter(MotionAlert.motion_level < 30)
        
        # Order by timestamp descending
        query = query.order_by(MotionAlert.timestamp.desc())
        
        # Paginate
        pagination = query.paginate(
            page=page, per_page=per_page, error_out=False
        )
        
        alerts = []
        for alert in pagination.items:
            severity_level = 'high' if alert.motion_level >= 70 else 'medium' if alert.motion_level >= 30 else 'low'
            
            alerts.append({
                'id': alert.id,
                'camera_id': alert.camera_id,
                'camera_name': alert.camera.name if alert.camera else f'Camera {alert.camera_id}',
                'timestamp': alert.timestamp.isoformat() + 'Z',  # ISO format with UTC timezone indicator
                'snapshot_path': alert.snapshot_path,
                'thumbnail': f"/static/{alert.snapshot_path}" if alert.snapshot_path else None,
                'motion_level': alert.motion_level,
                'severity': severity_level,
                'is_read': alert.is_read,
                'duration': 2.5,  # Default duration
                'activity_type': 'Motion Detected'
            })
        
        return jsonify({
            'alerts': alerts,
            'total_pages': pagination.pages,
            'current_page': pagination.page,
            'total_alerts': pagination.total,
            'has_next': pagination.has_next,
            'has_prev': pagination.has_prev
        })
    
    except Exception as e:
        print(f"Error in api_motion_alerts: {e}")
        return jsonify({"error": "Failed to load motion alerts"}), 500


@bp.route('/api/delete_motion_alert', methods=['POST'])
@login_required
def api_delete_motion_alert():
    """Delete a specific motion alert"""
    try:
        from ..models import MotionAlert
        
        data = request.get_json()
        alert_id = data.get('alert_id')
        
        if not alert_id:
            return jsonify({"error": "Alert ID is required"}), 400
        
        alert = MotionAlert.query.get(alert_id)
        if not alert:
            return jsonify({"error": "Alert not found"}), 404
        
        # Check user permissions
        if not current_user.is_admin:
            # Check if user has access to this camera
            user_sections = current_user.sections
            accessible_camera_ids = []
            for section in user_sections:
                for camera in section.cameras:
                    accessible_camera_ids.append(camera.id)
            
            if alert.camera_id not in accessible_camera_ids:
                return jsonify({"error": "Unauthorized"}), 403
        
        # Delete snapshot file if it exists
        import os
        if alert.snapshot_path:
            snapshot_file = os.path.join('app/static', alert.snapshot_path)
            if os.path.exists(snapshot_file):
                try:
                    os.remove(snapshot_file)
                except Exception as e:
                    print(f"Error deleting snapshot file: {e}")
        
        db.session.delete(alert)
        db.session.commit()
        
        return jsonify({"success": True, "message": "Alert deleted successfully"})
    
    except Exception as e:
        print(f"Error in api_delete_motion_alert: {e}")
        return jsonify({"error": "Failed to delete alert"}), 500


@bp.route('/api/delete_multiple_alerts', methods=['POST'])
@login_required
def api_delete_multiple_alerts():
    """Delete multiple motion alerts"""
    try:
        from ..models import MotionAlert
        
        data = request.get_json()
        alert_ids = data.get('alert_ids', [])
        
        if not alert_ids:
            return jsonify({"error": "Alert IDs are required"}), 400
        
        # Get alerts to delete
        alerts = MotionAlert.query.filter(MotionAlert.id.in_(alert_ids)).all()
        
        # Check user permissions
        if not current_user.is_admin:
            user_sections = current_user.sections
            accessible_camera_ids = []
            for section in user_sections:
                for camera in section.cameras:
                    accessible_camera_ids.append(camera.id)
            
            # Filter alerts by accessible cameras
            alerts = [alert for alert in alerts if alert.camera_id in accessible_camera_ids]
        
        # Delete snapshot files and database records
        deleted_count = 0
        for alert in alerts:
            # Delete snapshot file if it exists
            if alert.snapshot_path:
                snapshot_file = os.path.join('app/static', alert.snapshot_path)
                if os.path.exists(snapshot_file):
                    try:
                        os.remove(snapshot_file)
                    except Exception as e:
                        print(f"Error deleting snapshot file: {e}")
            
            db.session.delete(alert)
            deleted_count += 1
        
        db.session.commit()
        
        return jsonify({
            "success": True, 
            "message": f"{deleted_count} alerts deleted successfully",
            "deleted_count": deleted_count
        })
    
    except Exception as e:
        print(f"Error in api_delete_multiple_alerts: {e}")
        return jsonify({"error": "Failed to delete alerts"}), 500


@bp.route('/api/clear_all_motion_data', methods=['POST'])
@login_required
def api_clear_all_motion_data():
    """Clear all motion data - simplified version"""
    try:
        from ..models import MotionAlert
        import os
        
        # Get all alerts (for now, allow any logged-in user to clear all)
        # You can add more specific filtering later if needed
        alerts = MotionAlert.query.all()
        deleted_count = len(alerts)
        
        print(f"Found {deleted_count} alerts to delete")
        
        # Delete all snapshot files
        for alert in alerts:
            if alert.snapshot_path:
                snapshot_file = os.path.join('app/static', alert.snapshot_path)
                if os.path.exists(snapshot_file):
                    try:
                        os.remove(snapshot_file)
                        print(f"Deleted snapshot: {snapshot_file}")
                    except Exception as e:
                        print(f"Error deleting snapshot file: {e}")
        
        # Clear database
        MotionAlert.query.delete()
        db.session.commit()
        print(f"Deleted {deleted_count} alerts from database")
        
        # Also clear in-memory alerts from stream manager
        try:
            from ..stream_manager import stream_manager
            stream_manager.clear_all_motion_data()
            print("Cleared stream manager data")
        except Exception as e:
            print(f"Error clearing stream manager: {e}")
        
        return jsonify({
            "success": True,
            "message": f"All motion data cleared successfully",
            "deleted_count": deleted_count
        })
    
    except Exception as e:
        print(f"Error in api_clear_all_motion_data: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"error": "Failed to clear motion data"}), 500


@bp.route('/api/unread_alerts_count')
@login_required
def api_unread_alerts_count():
    """Get count of unread motion alerts"""
    try:
        from ..models import MotionAlert
        
        if current_user.is_admin:
            count = MotionAlert.query.filter_by(is_read=False).count()
        else:
            # For non-admin users, count only alerts from accessible cameras
            user_sections = current_user.sections
            accessible_camera_ids = []
            for section in user_sections:
                for camera in section.cameras:
                    accessible_camera_ids.append(camera.id)
            
            if accessible_camera_ids:
                count = MotionAlert.query.filter(
                    MotionAlert.is_read == False,
                    MotionAlert.camera_id.in_(accessible_camera_ids)
                ).count()
            else:
                count = 0
        
        return jsonify({"unread_count": count})
    
    except Exception as e:
        print(f"Error in api_unread_alerts_count: {e}")
        return jsonify({"unread_count": 0})


@bp.route('/api/mark_alerts_read', methods=['POST'])
@login_required
def api_mark_alerts_read():
    """Mark alerts as read"""
    try:
        from ..models import MotionAlert
        
        data = request.get_json()
        alert_ids = data.get('alert_ids', [])
        
        if not alert_ids:
            # Mark all accessible alerts as read
            if current_user.is_admin:
                MotionAlert.query.filter_by(is_read=False).update(
                    {MotionAlert.is_read: True}, synchronize_session=False
                )
            else:
                user_sections = current_user.sections
                accessible_camera_ids = []
                for section in user_sections:
                    for camera in section.cameras:
                        accessible_camera_ids.append(camera.id)
                
                if accessible_camera_ids:
                    MotionAlert.query.filter(
                        MotionAlert.is_read == False,
                        MotionAlert.camera_id.in_(accessible_camera_ids)
                    ).update(
                        {MotionAlert.is_read: True}, synchronize_session=False
                    )
        else:
            # Mark specific alerts as read
            alerts_to_update = MotionAlert.query.filter(MotionAlert.id.in_(alert_ids))
            
            if not current_user.is_admin:
                user_sections = current_user.sections
                accessible_camera_ids = []
                for section in user_sections:
                    for camera in section.cameras:
                        accessible_camera_ids.append(camera.id)
                
                alerts_to_update = alerts_to_update.filter(
                    MotionAlert.camera_id.in_(accessible_camera_ids)
                )
            
            alerts_to_update.update(
                {MotionAlert.is_read: True}, synchronize_session=False
            )
        
        db.session.commit()
        return jsonify({"success": True, "message": "Alerts marked as read"})
    
    except Exception as e:
        print(f"Error in api_mark_alerts_read: {e}")
        return jsonify({"error": "Failed to mark alerts as read"}), 500


@bp.route('/api/motion_snapshot/<int:alert_id>')
@login_required
def api_motion_snapshot(alert_id):
    """Serve motion snapshot images"""
    try:
        from ..models import MotionAlert
        from flask import send_file
        import os
        
        alert = MotionAlert.query.get_or_404(alert_id)
        
        # Check user permissions
        if not current_user.is_admin:
            user_sections = current_user.sections
            accessible_camera_ids = []
            for section in user_sections:
                for camera in section.cameras:
                    accessible_camera_ids.append(camera.id)
            
            if alert.camera_id not in accessible_camera_ids:
                return jsonify({"error": "Unauthorized"}), 403
        
        if not alert.snapshot_path:
            return jsonify({"error": "No snapshot available"}), 404
        
        snapshot_file = os.path.join('app/static', alert.snapshot_path)
        if not os.path.exists(snapshot_file):
            return jsonify({"error": "Snapshot file not found"}), 404
        
        return send_file(snapshot_file, mimetype='image/jpeg')
    
    except Exception as e:
        print(f"Error serving snapshot: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/api/create_test_alerts')
@login_required
def api_create_test_alerts():
    """Create test motion alerts for demonstration (admin only)"""
    try:
        if not current_user.is_admin:
            return jsonify({"error": "Unauthorized - Admin access required"}), 403
        
        from ..models import MotionAlert, Camera
        from datetime import datetime, timedelta
        import random
        
        # Get all cameras
        cameras = Camera.query.all()
        if not cameras:
            return jsonify({"error": "No cameras found. Please add cameras first."}), 400
        
        # Create test snapshot directory
        os.makedirs("app/static/motion_snapshots", exist_ok=True)
        
        # Create 5 test alerts
        test_alerts = []
        for i in range(5):
            camera = random.choice(cameras)
            
            # Random timestamp within last 24 hours
            now = datetime.utcnow()
            random_hours = random.randint(0, 24)
            random_minutes = random.randint(0, 59)
            alert_time = now - timedelta(hours=random_hours, minutes=random_minutes)
            
            # Random motion level
            motion_level = random.uniform(20, 95)
            
            # Create test alert
            alert = MotionAlert(
                camera_id=camera.id,
                timestamp=alert_time,
                snapshot_path=f"motion_snapshots/test_alert_{i+1}.jpg",
                motion_level=motion_level,
                is_read=random.choice([True, False])
            )
            
            db.session.add(alert)
            test_alerts.append({
                'camera': camera.name,
                'time': alert_time.isoformat(),
                'motion_level': motion_level
            })
        
        db.session.commit()
        
        return jsonify({
            "success": True,
            "message": "5 test motion alerts created successfully",
            "alerts": test_alerts
        })
    
    except Exception as e:
        print(f"Error creating test alerts: {e}")
        return jsonify({"error": "Failed to create test alerts"}), 500


@bp.route('/api/create_test_alert/<int:camera_id>')
@login_required
def api_create_test_alert(camera_id):
    """Create a single test motion alert for the given camera.

    Accessible to admin or users who have access to the camera via assigned sections.
    """
    try:
        from ..models import MotionAlert, Camera
        from datetime import datetime
        import os

        camera = Camera.query.get_or_404(camera_id)

        # Permission check for non-admin users
        if not current_user.is_admin:
            user_sections = current_user.sections
            accessible_camera_ids = []
            for section in user_sections:
                for cam in section.cameras:
                    accessible_camera_ids.append(cam.id)
            if camera_id not in accessible_camera_ids:
                return jsonify({"error": "Unauthorized - no access to this camera"}), 403

        # Ensure snapshot dir exists
        snapshot_dir = os.path.join('app', 'static', 'motion_snapshots')
        os.makedirs(snapshot_dir, exist_ok=True)

        # Create a simple placeholder image as snapshot
        try:
            import numpy as np
            import cv2
            img = np.zeros((480, 640, 3), dtype=np.uint8)
            timestamp_str = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
            text = f"Test Alert {camera_id} {timestamp_str}"
            cv2.putText(img, text, (30, 240), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
            filename = f"camera_{camera_id}_test_alert_{timestamp_str}.jpg"
            filepath = os.path.join(snapshot_dir, filename)
            cv2.imwrite(filepath, img)
            snapshot_path = f"motion_snapshots/{filename}"
        except Exception:
            # Fallback: just reference a default placeholder file (may not exist)
            snapshot_path = None

        # Motion level set to an arbitrary medium value for UI
        motion_level = 50.0

        alert = MotionAlert(
            camera_id=camera_id,
            timestamp=datetime.utcnow(),
            snapshot_path=snapshot_path,
            motion_level=motion_level,
            is_read=False
        )
        db.session.add(alert)
        db.session.commit()

        return jsonify({"success": True, "message": "Test alert created", "alert_id": alert.id})

    except Exception as e:
        print(f"Error creating single test alert: {e}")
        return jsonify({"error": "Failed to create test alert"}), 500

