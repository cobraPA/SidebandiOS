#import "bridge.h"

NSString * const kBGTaskSyncIdentifier = @"net.reticulum.sideband.sync";
NSString * const kBGTaskRefreshIdentifier = @"net.reticulum.sideband.refresh";

@implementation bridge {
    BGTask *_currentSyncTask;
    BGTask *_currentRefreshTask;
}

CMAltimeter *altimeterManager;

+ (bridge *)sharedInstance {
    static bridge *instance = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        instance = [[bridge alloc] init];
    });
    return instance;
}

- (id)init {
    if (self = [super init]) {
        self.motionManager = [[CMMotionManager alloc] init];
        queue = [[NSOperationQueue alloc] init];
        self.bgTasksRegistered = NO;
        self.syncTaskPending = NO;
        self.refreshTaskPending = NO;
        self.notificationPermissionGranted = NO;
        _currentSyncTask = nil;
        _currentRefreshTask = nil;
    }
    return self;
}

#pragma mark - Background Tasks

- (BOOL)registerBackgroundTasks {
    if (self.bgTasksRegistered) {
        return YES;
    }

    __weak typeof(self) weakSelf = self;

    // Register the processing task (longer sync operations, ~30s)
    BOOL syncRegistered = [[BGTaskScheduler sharedScheduler]
        registerForTaskWithIdentifier:kBGTaskSyncIdentifier
        usingQueue:nil
        launchHandler:^(BGTask * _Nonnull task) {
            [weakSelf handleSyncTask:(BGProcessingTask *)task];
        }];

    if (!syncRegistered) {
        NSLog(@"[bridge] Failed to register sync BGTask");
        return NO;
    }

    // Register the refresh task (quick announce, ~30s)
    BOOL refreshRegistered = [[BGTaskScheduler sharedScheduler]
        registerForTaskWithIdentifier:kBGTaskRefreshIdentifier
        usingQueue:nil
        launchHandler:^(BGTask * _Nonnull task) {
            [weakSelf handleRefreshTask:(BGAppRefreshTask *)task];
        }];

    if (!refreshRegistered) {
        NSLog(@"[bridge] Failed to register refresh BGTask");
        return NO;
    }

    self.bgTasksRegistered = YES;
    NSLog(@"[bridge] Background tasks registered successfully");
    return YES;
}

- (BOOL)scheduleSyncTaskWithEarliestBegin:(double)seconds {
    if (!self.bgTasksRegistered) {
        NSLog(@"[bridge] Cannot schedule sync: tasks not registered");
        return NO;
    }

    BGProcessingTaskRequest *request = [[BGProcessingTaskRequest alloc]
        initWithIdentifier:kBGTaskSyncIdentifier];
    request.earliestBeginDate = [NSDate dateWithTimeIntervalSinceNow:seconds];
    request.requiresNetworkConnectivity = YES;
    request.requiresExternalPower = NO;

    NSError *error = nil;
    BOOL success = [[BGTaskScheduler sharedScheduler] submitTaskRequest:request error:&error];
    if (!success) {
        NSLog(@"[bridge] Failed to schedule sync task: %@", error);
    } else {
        NSLog(@"[bridge] Sync task scheduled (earliest in %.0fs)", seconds);
    }
    return success;
}

- (BOOL)scheduleRefreshTaskWithEarliestBegin:(double)seconds {
    if (!self.bgTasksRegistered) {
        NSLog(@"[bridge] Cannot schedule refresh: tasks not registered");
        return NO;
    }

    BGAppRefreshTaskRequest *request = [[BGAppRefreshTaskRequest alloc]
        initWithIdentifier:kBGTaskRefreshIdentifier];
    request.earliestBeginDate = [NSDate dateWithTimeIntervalSinceNow:seconds];

    NSError *error = nil;
    BOOL success = [[BGTaskScheduler sharedScheduler] submitTaskRequest:request error:&error];
    if (!success) {
        NSLog(@"[bridge] Failed to schedule refresh task: %@", error);
    } else {
        NSLog(@"[bridge] Refresh task scheduled (earliest in %.0fs)", seconds);
    }
    return success;
}

- (void)handleSyncTask:(BGProcessingTask *)task {
    NSLog(@"[bridge] Sync BGTask fired");
    _currentSyncTask = task;
    self.syncTaskPending = YES;

    // Set expiration handler — if Python doesn't complete in time, mark failed
    __weak typeof(self) weakSelf = self;
    task.expirationHandler = ^{
        typeof(self) strongSelf = weakSelf;
        if (strongSelf) {
            NSLog(@"[bridge] Sync task expired before Python completed");
            strongSelf.syncTaskPending = NO;
            [task setTaskCompletedWithSuccess:NO];
            strongSelf->_currentSyncTask = nil;
        }
    };
}

- (void)handleRefreshTask:(BGAppRefreshTask *)task {
    NSLog(@"[bridge] Refresh BGTask fired");
    _currentRefreshTask = task;
    self.refreshTaskPending = YES;

    __weak typeof(self) weakSelf = self;
    task.expirationHandler = ^{
        typeof(self) strongSelf = weakSelf;
        if (strongSelf) {
            NSLog(@"[bridge] Refresh task expired before Python completed");
            strongSelf.refreshTaskPending = NO;
            [task setTaskCompletedWithSuccess:NO];
            strongSelf->_currentRefreshTask = nil;
        }
    };
}

- (void)completeSyncTask:(BOOL)success {
    if (_currentSyncTask != nil) {
        [_currentSyncTask setTaskCompletedWithSuccess:success];
        NSLog(@"[bridge] Sync task completed (success=%d)", success);
        _currentSyncTask = nil;
    }
    self.syncTaskPending = NO;
}

- (void)completeRefreshTask:(BOOL)success {
    if (_currentRefreshTask != nil) {
        [_currentRefreshTask setTaskCompletedWithSuccess:success];
        NSLog(@"[bridge] Refresh task completed (success=%d)", success);
        _currentRefreshTask = nil;
    }
    self.refreshTaskPending = NO;
}

#pragma mark - Notifications

- (void)requestNotificationPermission {
    UNUserNotificationCenter *center = [UNUserNotificationCenter currentNotificationCenter];
    UNAuthorizationOptions options = UNAuthorizationOptionAlert | UNAuthorizationOptionSound | UNAuthorizationOptionBadge;

    __weak typeof(self) weakSelf = self;
    [center requestAuthorizationWithOptions:options completionHandler:^(BOOL granted, NSError * _Nullable error) {
        weakSelf.notificationPermissionGranted = granted;
        if (error) {
            NSLog(@"[bridge] Notification permission error: %@", error);
        } else {
            NSLog(@"[bridge] Notification permission %@", granted ? @"granted" : @"denied");
        }
    }];
}

- (void)postNotificationWithTitle:(NSString *)title body:(NSString *)body {
    if (!self.notificationPermissionGranted) {
        NSLog(@"[bridge] Cannot post notification: permission not granted");
        return;
    }

    UNMutableNotificationContent *content = [[UNMutableNotificationContent alloc] init];
    content.title = title;
    content.body = body;
    content.sound = [UNNotificationSound defaultSound];

    UNTimeIntervalNotificationTrigger *trigger =
        [UNTimeIntervalNotificationTrigger triggerWithTimeInterval:1.0 repeats:NO];

    NSString *identifier = [[NSUUID UUID] UUIDString];
    UNNotificationRequest *request =
        [UNNotificationRequest requestWithIdentifier:identifier content:content trigger:trigger];

    UNUserNotificationCenter *center = [UNUserNotificationCenter currentNotificationCenter];
    [center addNotificationRequest:request withCompletionHandler:^(NSError * _Nullable error) {
        if (error) {
            NSLog(@"[bridge] Failed to post notification: %@", error);
        } else {
            NSLog(@"[bridge] Notification posted: %@", title);
        }
    }];
}

#pragma mark - CoreMotion

- (void)startAccelerometer {
    if ([self.motionManager isAccelerometerAvailable] == YES) {
        [self.motionManager startAccelerometerUpdatesToQueue:queue withHandler:^(CMAccelerometerData *accelerometerData, NSError *error) {
            self.ac_x = accelerometerData.acceleration.x;
            self.ac_y = accelerometerData.acceleration.y;
            self.ac_z = accelerometerData.acceleration.z;
        }];
    }
}

- (void)startGyroscope {
    if ([self.motionManager isGyroAvailable] == YES) {
        [self.motionManager startGyroUpdatesToQueue:queue withHandler:^(CMGyroData *gyroData, NSError *error) {
            self.gy_x = gyroData.rotationRate.x;
            self.gy_y = gyroData.rotationRate.y;
            self.gy_z = gyroData.rotationRate.z;
        }];
    }
}

- (void)startMagnetometer {
    if (self.motionManager.magnetometerAvailable) {
        [self.motionManager startMagnetometerUpdatesToQueue:queue withHandler:^(CMMagnetometerData *magnetometerData, NSError *error) {
            self.mg_x = magnetometerData.magneticField.x;
            self.mg_y = magnetometerData.magneticField.y;
            self.mg_z = magnetometerData.magneticField.z;
        }];
    }
}

- (void)startDeviceMotion {
    if (self.motionManager.deviceMotionAvailable) {
        [self.motionManager startDeviceMotionUpdatesUsingReferenceFrame:CMAttitudeReferenceFrameXTrueNorthZVertical toQueue:queue withHandler:^(CMDeviceMotion *deviceMotion, NSError *error) {
            self.sp_roll = deviceMotion.attitude.roll;
            self.sp_pitch = deviceMotion.attitude.pitch;
            self.sp_yaw = deviceMotion.attitude.yaw;

            self.g_x = deviceMotion.gravity.x;
            self.g_y = deviceMotion.gravity.y;
            self.g_z = deviceMotion.gravity.z;

            self.rotation_rate_x = deviceMotion.rotationRate.x;
            self.rotation_rate_y = deviceMotion.rotationRate.y;
            self.rotation_rate_z = deviceMotion.rotationRate.z;

            self.user_acc_x = deviceMotion.userAcceleration.x;
            self.user_acc_y = deviceMotion.userAcceleration.y;
            self.user_acc_z = deviceMotion.userAcceleration.z;

            self.q_x = deviceMotion.attitude.quaternion.x;
            self.q_y = deviceMotion.attitude.quaternion.y;
            self.q_z = deviceMotion.attitude.quaternion.z;
            self.q_w = deviceMotion.attitude.quaternion.w;
        }];
    }
}

- (void)startDeviceMotionWithReferenceFrame {
    if (self.motionManager.deviceMotionAvailable) {
        [self.motionManager startDeviceMotionUpdatesUsingReferenceFrame:CMAttitudeReferenceFrameXArbitraryCorrectedZVertical toQueue:queue withHandler:^(CMDeviceMotion *deviceMotion, NSError *error) {
            self.mf_x = deviceMotion.magneticField.field.x;
            self.mf_y = deviceMotion.magneticField.field.y;
            self.mf_z = deviceMotion.magneticField.field.z;
        }];
    }
}

- (void)startRelativeAltitude {
    if ([CMAltimeter isRelativeAltitudeAvailable]) {
        altimeterManager = [[CMAltimeter alloc] init];
        [altimeterManager startRelativeAltitudeUpdatesToQueue:queue withHandler:^(CMAltitudeData *altitudeData, NSError *error) {
            self.relative_altitude = altitudeData.relativeAltitude.floatValue;
            self.pressure = altitudeData.pressure.floatValue;
        }];
    }
}

- (void)stopAccelerometer {
    [self.motionManager stopAccelerometerUpdates];
}

- (void)stopGyroscope {
    [self.motionManager stopGyroUpdates];
}

- (void)stopMagnetometer {
    [self.motionManager stopMagnetometerUpdates];
}

- (void)stopDeviceMotion {
    [self.motionManager stopDeviceMotionUpdates];
}

- (void)stopRelativeAltitude {
    [altimeterManager stopRelativeAltitudeUpdates];
}

- (void)dealloc {
    [self.motionManager release];
    [queue release];
    [super dealloc];
}

@end
