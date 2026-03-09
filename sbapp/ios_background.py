"""iOS Background Task Manager for Reticulum/Sideband.

Uses pyobjus to register BGProcessingTask and BGAppRefreshTask with iOS
BGTaskScheduler. This allows the app to periodically wake up and:
  1. Send an RNS announce
  2. Sync with LXMF propagation nodes for new messages
  3. Post a local notification if new messages arrived

Usage:
    from ios_background import IOSBackgroundManager
    bg_manager = IOSBackgroundManager(sideband_core)
    bg_manager.register_tasks()   # Call once during app startup
    bg_manager.schedule_sync()    # Schedule next background sync
"""

import RNS
import time
import threading

TASK_ID_SYNC = "net.reticulum.sideband.sync"
TASK_ID_REFRESH = "net.reticulum.sideband.refresh"


class IOSBackgroundManager:
    """Manages iOS background task scheduling for RNS announce + LXMF sync."""

    def __init__(self, sideband_core):
        self.sideband = sideband_core
        self._registered = False
        self._scheduler = None
        self._notification_center = None

    def register_tasks(self):
        """Register background task identifiers with BGTaskScheduler.

        Must be called during application launch (before applicationDidFinishLaunching returns).
        In kivy-ios, the Python main.py runs during this phase so timing is correct.
        """
        if self._registered:
            return

        try:
            from pyobjus import autoclass, objc_str
            from pyobjus.dylib_manager import load_framework

            load_framework("/System/Library/Frameworks/BackgroundTasks.framework")

            BGTaskScheduler = autoclass("BGTaskScheduler")
            self._scheduler = BGTaskScheduler.sharedScheduler()

            # Register the processing task (for longer sync operations)
            self._scheduler.registerForTaskWithIdentifier_usingQueue_launchHandler_(
                objc_str(TASK_ID_SYNC),
                None,  # None = main queue
                self._handle_sync_task,
            )

            # Register the refresh task (for quick announce)
            self._scheduler.registerForTaskWithIdentifier_usingQueue_launchHandler_(
                objc_str(TASK_ID_REFRESH),
                None,
                self._handle_refresh_task,
            )

            self._registered = True
            RNS.log("iOS background tasks registered", RNS.LOG_DEBUG)

        except Exception as e:
            RNS.log(f"Failed to register iOS background tasks: {e}", RNS.LOG_ERROR)
            RNS.log("Background sync will not be available", RNS.LOG_WARNING)

    def schedule_sync(self, earliest_begin=15 * 60):
        """Schedule a background processing task for announce + propagation sync.

        Args:
            earliest_begin: Minimum seconds from now before the task can run.
                           Default 15 minutes (iOS minimum for processing tasks).
        """
        if not self._registered or self._scheduler is None:
            RNS.log("Cannot schedule sync: background tasks not registered", RNS.LOG_WARNING)
            return False

        try:
            from pyobjus import autoclass, objc_str

            BGProcessingTaskRequest = autoclass("BGProcessingTaskRequest")
            request = BGProcessingTaskRequest.alloc().initWithIdentifier_(
                objc_str(TASK_ID_SYNC)
            )
            request.setEarliestBeginDate_(
                autoclass("NSDate").dateWithTimeIntervalSinceNow_(float(earliest_begin))
            )
            request.setRequiresNetworkConnectivity_(True)
            request.setRequiresExternalPower_(False)

            self._scheduler.submitTaskRequest_error_(request, None)
            RNS.log(
                f"iOS background sync scheduled (earliest in {earliest_begin}s)",
                RNS.LOG_DEBUG,
            )
            return True

        except Exception as e:
            RNS.log(f"Failed to schedule iOS background sync: {e}", RNS.LOG_ERROR)
            return False

    def schedule_refresh(self, earliest_begin=15 * 60):
        """Schedule a background app refresh task for a quick announce.

        Args:
            earliest_begin: Minimum seconds from now before the task can run.
        """
        if not self._registered or self._scheduler is None:
            return False

        try:
            from pyobjus import autoclass, objc_str

            BGAppRefreshTaskRequest = autoclass("BGAppRefreshTaskRequest")
            request = BGAppRefreshTaskRequest.alloc().initWithIdentifier_(
                objc_str(TASK_ID_REFRESH)
            )
            request.setEarliestBeginDate_(
                autoclass("NSDate").dateWithTimeIntervalSinceNow_(float(earliest_begin))
            )

            self._scheduler.submitTaskRequest_error_(request, None)
            RNS.log(
                f"iOS background refresh scheduled (earliest in {earliest_begin}s)",
                RNS.LOG_DEBUG,
            )
            return True

        except Exception as e:
            RNS.log(f"Failed to schedule iOS background refresh: {e}", RNS.LOG_ERROR)
            return False

    def _handle_sync_task(self, task):
        """Called by iOS when BGProcessingTask fires. Runs announce + propagation sync."""
        RNS.log("iOS background sync task started", RNS.LOG_DEBUG)

        def sync_work():
            try:
                result = self.sideband.headless_sync(timeout=25)
                RNS.log(f"iOS background sync result: {result}", RNS.LOG_DEBUG)

                if result.get("new_messages", 0) > 0:
                    self._post_notification(
                        "New Messages",
                        f"Received {result['new_messages']} new message(s)",
                    )

                task.setTaskCompletedWithSuccess_(True)

            except Exception as e:
                RNS.log(f"iOS background sync failed: {e}", RNS.LOG_ERROR)
                task.setTaskCompletedWithSuccess_(False)

            # Schedule next sync
            self.schedule_sync()

        # Set expiration handler
        task.setExpirationHandler_(lambda: task.setTaskCompletedWithSuccess_(False))

        # Run sync in a thread so we don't block the main queue
        thread = threading.Thread(target=sync_work, daemon=True)
        thread.start()

    def _handle_refresh_task(self, task):
        """Called by iOS when BGAppRefreshTask fires. Sends a quick announce."""
        RNS.log("iOS background refresh task started", RNS.LOG_DEBUG)

        def refresh_work():
            try:
                if self.sideband.message_router is not None:
                    self.sideband.lxmf_announce()
                    RNS.log("iOS background refresh: announce sent", RNS.LOG_DEBUG)

                task.setTaskCompletedWithSuccess_(True)

            except Exception as e:
                RNS.log(f"iOS background refresh failed: {e}", RNS.LOG_ERROR)
                task.setTaskCompletedWithSuccess_(False)

            # Schedule next refresh
            self.schedule_refresh()

        task.setExpirationHandler_(lambda: task.setTaskCompletedWithSuccess_(False))

        thread = threading.Thread(target=refresh_work, daemon=True)
        thread.start()

    def _post_notification(self, title, body):
        """Post a local iOS notification for new messages."""
        try:
            from pyobjus import autoclass, objc_str
            from pyobjus.dylib_manager import load_framework

            load_framework("/System/Library/Frameworks/UserNotifications.framework")

            UNUserNotificationCenter = autoclass("UNUserNotificationCenter")
            UNMutableNotificationContent = autoclass("UNMutableNotificationContent")
            UNNotificationRequest = autoclass("UNNotificationRequest")
            UNTimeIntervalNotificationTrigger = autoclass(
                "UNTimeIntervalNotificationTrigger"
            )
            NSUUID = autoclass("NSUUID")

            content = UNMutableNotificationContent.alloc().init()
            content.setTitle_(objc_str(title))
            content.setBody_(objc_str(body))
            content.setSound_(
                autoclass("UNNotificationSound").defaultSound()
            )

            trigger = UNTimeIntervalNotificationTrigger.triggerWithTimeInterval_repeats_(
                1.0, False
            )

            request_id = NSUUID.UUID().UUIDString()
            request = UNNotificationRequest.requestWithIdentifier_content_trigger_(
                request_id, content, trigger
            )

            center = UNUserNotificationCenter.currentNotificationCenter()
            center.addNotificationRequest_withCompletionHandler_(request, None)

            RNS.log(f"iOS notification posted: {title}", RNS.LOG_DEBUG)

        except Exception as e:
            RNS.log(f"Failed to post iOS notification: {e}", RNS.LOG_ERROR)

    def request_notification_permission(self):
        """Request permission to show local notifications. Call once on first run."""
        try:
            from pyobjus import autoclass
            from pyobjus.dylib_manager import load_framework

            load_framework("/System/Library/Frameworks/UserNotifications.framework")

            UNUserNotificationCenter = autoclass("UNUserNotificationCenter")
            center = UNUserNotificationCenter.currentNotificationCenter()

            # UNAuthorizationOptionAlert | UNAuthorizationOptionSound | UNAuthorizationOptionBadge
            options = (1 << 0) | (1 << 1) | (1 << 2)
            center.requestAuthorizationWithOptions_completionHandler_(options, None)

            RNS.log("iOS notification permission requested", RNS.LOG_DEBUG)

        except Exception as e:
            RNS.log(f"Failed to request notification permission: {e}", RNS.LOG_ERROR)
