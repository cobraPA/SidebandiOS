"""iOS Background Task Manager for Reticulum/Sideband.

Uses the native ObjC `bridge` singleton (registered in main.m during app launch)
to manage BGProcessingTask and BGAppRefreshTask. The bridge handles all ObjC
block callbacks natively; Python polls the bridge's properties to detect when
a background task fires and runs headless_sync accordingly.

Architecture:
  main.m          →  bridge.sharedInstance().registerBackgroundTasks()  (at launch)
  bridge.m        →  BGTaskScheduler handler sets syncTaskPending=YES
  Python (this)   →  polls syncTaskPending, runs headless_sync, calls completeSyncTask

Usage:
    from ios_background import IOSBackgroundManager
    bg_manager = IOSBackgroundManager(sideband_core)
    bg_manager.start()            # Start polling for background task wakeups
    bg_manager.schedule_sync()    # Schedule next background sync
"""

import RNS
import time
import threading


SYNC_POLL_INTERVAL = 0.5  # How often to check if a BGTask fired (seconds)


class IOSBackgroundManager:
    """Manages iOS background task scheduling for RNS announce + LXMF sync."""

    def __init__(self, sideband_core):
        self.sideband = sideband_core
        self._bridge = None
        self._poll_thread = None
        self._running = False
        self._load_bridge()

    def _load_bridge(self):
        """Get the shared bridge singleton via pyobjus."""
        try:
            from pyobjus import autoclass
            Bridge = autoclass("bridge")
            self._bridge = Bridge.sharedInstance()

            if self._bridge.bgTasksRegistered:
                RNS.log("iOS bridge: background tasks already registered (native)", RNS.LOG_DEBUG)
            else:
                RNS.log("iOS bridge: background tasks NOT registered — main.m may not have run registerBackgroundTasks", RNS.LOG_WARNING)

        except Exception as e:
            RNS.log(f"Failed to load iOS bridge: {e}", RNS.LOG_ERROR)
            self._bridge = None

    @property
    def available(self):
        return self._bridge is not None and self._bridge.bgTasksRegistered

    def start(self):
        """Start the background task poll thread."""
        if not self.available:
            RNS.log("iOS background manager: bridge not available, not starting poll thread", RNS.LOG_WARNING)
            return

        if self._running:
            return

        self._running = True
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()
        RNS.log("iOS background task poll thread started", RNS.LOG_DEBUG)

    def stop(self):
        self._running = False

    def schedule_sync(self, earliest_begin=15 * 60):
        """Schedule a background processing task for announce + propagation sync."""
        if not self.available:
            return False

        try:
            result = self._bridge.scheduleSyncTaskWithEarliestBegin_(float(earliest_begin))
            if result:
                RNS.log(f"iOS background sync scheduled (earliest in {earliest_begin}s)", RNS.LOG_DEBUG)
            return bool(result)
        except Exception as e:
            RNS.log(f"Failed to schedule iOS background sync: {e}", RNS.LOG_ERROR)
            return False

    def schedule_refresh(self, earliest_begin=15 * 60):
        """Schedule a background app refresh task for a quick announce."""
        if not self.available:
            return False

        try:
            result = self._bridge.scheduleRefreshTaskWithEarliestBegin_(float(earliest_begin))
            if result:
                RNS.log(f"iOS background refresh scheduled (earliest in {earliest_begin}s)", RNS.LOG_DEBUG)
            return bool(result)
        except Exception as e:
            RNS.log(f"Failed to schedule iOS background refresh: {e}", RNS.LOG_ERROR)
            return False

    def request_notification_permission(self):
        """Request permission to show local notifications."""
        if self._bridge is None:
            return

        try:
            self._bridge.requestNotificationPermission()
            RNS.log("iOS notification permission requested", RNS.LOG_DEBUG)
        except Exception as e:
            RNS.log(f"Failed to request notification permission: {e}", RNS.LOG_ERROR)

    def _poll_loop(self):
        """Poll the native bridge for pending background tasks and handle them."""
        while self._running:
            try:
                if self._bridge is not None:
                    if self._bridge.syncTaskPending:
                        self._handle_sync()

                    if self._bridge.refreshTaskPending:
                        self._handle_refresh()

            except Exception as e:
                RNS.log(f"iOS background poll error: {e}", RNS.LOG_ERROR)

            time.sleep(SYNC_POLL_INTERVAL)

    def _handle_sync(self):
        """Handle a sync background task: announce + propagation sync."""
        RNS.log("iOS background sync task detected, running headless sync", RNS.LOG_DEBUG)
        success = False

        try:
            result = self.sideband.headless_sync(timeout=25)
            RNS.log(f"iOS background sync result: {result}", RNS.LOG_DEBUG)
            success = True

            if result.get("new_messages", 0) > 0:
                self._post_notification(
                    "New Messages",
                    f"Received {result['new_messages']} new message(s)",
                )

        except Exception as e:
            RNS.log(f"iOS background sync failed: {e}", RNS.LOG_ERROR)

        try:
            self._bridge.completeSyncTask_(success)
        except Exception as e:
            RNS.log(f"Failed to complete sync task: {e}", RNS.LOG_ERROR)

        # Schedule next sync
        self.schedule_sync()

    def _handle_refresh(self):
        """Handle a refresh background task: quick announce."""
        RNS.log("iOS background refresh task detected, sending announce", RNS.LOG_DEBUG)
        success = False

        try:
            if self.sideband.message_router is not None:
                self.sideband.lxmf_announce()
                RNS.log("iOS background refresh: announce sent", RNS.LOG_DEBUG)
                success = True

        except Exception as e:
            RNS.log(f"iOS background refresh failed: {e}", RNS.LOG_ERROR)

        try:
            self._bridge.completeRefreshTask_(success)
        except Exception as e:
            RNS.log(f"Failed to complete refresh task: {e}", RNS.LOG_ERROR)

        # Schedule next refresh
        self.schedule_refresh()

    def _post_notification(self, title, body):
        """Post a local iOS notification via the native bridge."""
        if self._bridge is None:
            return

        try:
            from pyobjus import objc_str
            self._bridge.postNotificationWithTitle_body_(objc_str(title), objc_str(body))
            RNS.log(f"iOS notification posted: {title}", RNS.LOG_DEBUG)
        except Exception as e:
            RNS.log(f"Failed to post iOS notification: {e}", RNS.LOG_ERROR)
