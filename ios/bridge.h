#import <Foundation/Foundation.h>
#import <CoreMotion/CoreMotion.h>
#import <BackgroundTasks/BackgroundTasks.h>
#import <UserNotifications/UserNotifications.h>

// Task identifiers — must match Info.plist BGTaskSchedulerPermittedIdentifiers
extern NSString * const kBGTaskSyncIdentifier;
extern NSString * const kBGTaskRefreshIdentifier;

@interface bridge : NSObject {
    NSOperationQueue *queue;
}

+ (bridge *)sharedInstance;

@property (strong, nonatomic) CMMotionManager *motionManager;

// --- CoreMotion sensor properties ---
@property (nonatomic) double ac_x;
@property (nonatomic) double ac_y;
@property (nonatomic) double ac_z;

@property (nonatomic) double gy_x;
@property (nonatomic) double gy_y;
@property (nonatomic) double gy_z;

@property (nonatomic) double mg_x;
@property (nonatomic) double mg_y;
@property (nonatomic) double mg_z;

@property (nonatomic) double sp_yaw;
@property (nonatomic) double sp_pitch;
@property (nonatomic) double sp_roll;

@property (nonatomic) double g_x;
@property (nonatomic) double g_y;
@property (nonatomic) double g_z;

@property (nonatomic) double q_x;
@property (nonatomic) double q_y;
@property (nonatomic) double q_z;
@property (nonatomic) double q_w;

@property (nonatomic) double rotation_rate_x;
@property (nonatomic) double rotation_rate_y;
@property (nonatomic) double rotation_rate_z;

@property (nonatomic) double user_acc_x;
@property (nonatomic) double user_acc_y;
@property (nonatomic) double user_acc_z;

@property (nonatomic) double mf_x;
@property (nonatomic) double mf_y;
@property (nonatomic) double mf_z;

@property (nonatomic) double relative_altitude;
@property (nonatomic) double pressure;

// --- Background task state (readable from Python via pyobjus) ---
@property (nonatomic) BOOL bgTasksRegistered;
@property (nonatomic) BOOL syncTaskPending;     // True when iOS fired a sync BGTask
@property (nonatomic) BOOL refreshTaskPending;   // True when iOS fired a refresh BGTask
@property (nonatomic) BOOL notificationPermissionGranted;

// --- Background task methods ---
- (BOOL)registerBackgroundTasks;
- (BOOL)scheduleSyncTaskWithEarliestBegin:(double)seconds;
- (BOOL)scheduleRefreshTaskWithEarliestBegin:(double)seconds;
- (void)completeSyncTask:(BOOL)success;
- (void)completeRefreshTask:(BOOL)success;

// --- Notifications ---
- (void)requestNotificationPermission;
- (void)postNotificationWithTitle:(NSString *)title body:(NSString *)body;

// --- CoreMotion methods ---
- (void)startAccelerometer;
- (void)startGyroscope;
- (void)startMagnetometer;
- (void)startDeviceMotion;
- (void)startDeviceMotionWithReferenceFrame;
- (void)startRelativeAltitude;
- (void)stopAccelerometer;
- (void)stopGyroscope;
- (void)stopMagnetometer;
- (void)stopDeviceMotion;
- (void)stopRelativeAltitude;

@end
