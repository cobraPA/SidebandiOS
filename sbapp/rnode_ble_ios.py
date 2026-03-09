"""iOS CoreBluetooth-based BLE connection for RNode.

Replaces the upstream `bleak`-based BLEConnection with a pyobjus-backed
CoreBluetooth implementation. This module provides an `IOSBLEConnection`
class that implements the same serial-like interface (is_open, in_waiting,
read, write, close) expected by RNS RNodeInterface.

The connection flow:
  1. CBCentralManager scans for peripherals advertising the Nordic UART Service
  2. Filters by device name ("RNode ..." prefix) or specific address/name
  3. Connects and discovers UART service + characteristics
  4. Subscribes to TX characteristic notifications (RNode → iOS)
  5. Writes to RX characteristic (iOS → RNode)
  6. Data is queued in the owner's ble_rx_queue / ble_tx_queue

Usage:
    From RNodeInterface, when platform is iOS, instantiate IOSBLEConnection
    instead of BLEConnection.
"""

import RNS
import time
import threading

UART_SERVICE_UUID = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
UART_RX_CHAR_UUID = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
UART_TX_CHAR_UUID = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"

SCAN_TIMEOUT = 2.0
CONNECT_TIMEOUT = 5.0


class IOSBLEConnection:
    """CoreBluetooth-based BLE connection for RNode on iOS.

    Drop-in replacement for the upstream bleak-based BLEConnection.
    Implements the same interface: is_open, in_waiting, read(), write(), close().
    """

    UART_SERVICE_UUID = UART_SERVICE_UUID
    UART_RX_CHAR_UUID = UART_RX_CHAR_UUID
    UART_TX_CHAR_UUID = UART_TX_CHAR_UUID
    SCAN_TIMEOUT = SCAN_TIMEOUT
    CONNECT_TIMEOUT = CONNECT_TIMEOUT
    bleak = None  # Compatibility with upstream checks

    def __init__(self, owner=None, target_name=None, target_bt_addr=None):
        self.owner = owner
        self.target_name = target_name
        self.target_bt_addr = target_bt_addr
        self.connected = False
        self.running = True
        self.should_run = True
        self.must_disconnect = False
        self.connect_job_running = False
        self.device_disappeared = False

        # CoreBluetooth objects (set during connection)
        self._central_manager = None
        self._peripheral = None
        self._rx_characteristic = None  # Write to RNode (6E400002)
        self._tx_characteristic = None  # Notify from RNode (6E400003)
        self._max_write_len = 20       # Default BLE MTU payload, updated after connection
        self._scan_found_event = threading.Event()
        self._connect_event = threading.Event()
        self._service_event = threading.Event()

        # pyobjus imports (deferred to avoid import errors on non-iOS)
        self._objc_classes = {}
        self._load_frameworks()

        self.connection_thread = threading.Thread(target=self._connection_job, daemon=True)
        self.connection_thread.start()

    @property
    def is_open(self):
        return self.connected

    @property
    def in_waiting(self):
        return len(self.owner.ble_rx_queue) > 0

    def write(self, data_bytes):
        with self.owner.ble_tx_lock:
            self.owner.ble_tx_queue += data_bytes
            return len(data_bytes)

    def read(self, n):
        with self.owner.ble_rx_lock:
            data = self.owner.ble_rx_queue[:n]
            self.owner.ble_rx_queue = self.owner.ble_rx_queue[n:]
            return data

    def close(self):
        if self.connected and self._peripheral is not None:
            RNS.log(f"Disconnecting iOS BLE device from {self.owner}", RNS.LOG_DEBUG)
            self.must_disconnect = True
            while self.connect_job_running:
                time.sleep(0.1)

    def cleanup(self):
        try:
            if self._central_manager is not None and self._peripheral is not None:
                self._central_manager.cancelPeripheralConnection_(self._peripheral)
        except Exception as e:
            RNS.log(f"Error disconnecting iOS BLE device: {e}", RNS.LOG_ERROR)

        self.should_run = False

    def _load_frameworks(self):
        """Load CoreBluetooth framework via pyobjus."""
        try:
            from pyobjus import autoclass, objc_str
            from pyobjus.dylib_manager import load_framework

            load_framework("/System/Library/Frameworks/CoreBluetooth.framework")

            self._objc_classes["CBCentralManager"] = autoclass("CBCentralManager")
            self._objc_classes["CBUUID"] = autoclass("CBUUID")
            self._objc_classes["NSArray"] = autoclass("NSArray")
            self._objc_classes["NSDictionary"] = autoclass("NSDictionary")
            self._objc_classes["NSNumber"] = autoclass("NSNumber")
            self._objc_classes["objc_str"] = objc_str

            RNS.log("iOS CoreBluetooth framework loaded", RNS.LOG_DEBUG)
        except Exception as e:
            RNS.log(f"Failed to load CoreBluetooth: {e}", RNS.LOG_ERROR)
            self.should_run = False

    def _connection_job(self):
        """Main connection loop — scan, connect, service data, reconnect."""
        while self.should_run:
            if self._peripheral is None:
                self._scan_for_device()

            if self._peripheral is not None and not self.connected:
                self._connect_device()

            if self.connected and not self.must_disconnect:
                self._service_outbound_data()
            elif self.must_disconnect:
                self._disconnect()
                break

            time.sleep(0.5)

        self.cleanup()
        self.running = False
        self.connect_job_running = False
        RNS.log(f"iOS BLE connection job for {self.owner} ended", RNS.LOG_DEBUG)

    def _scan_for_device(self):
        """Scan for RNode peripherals advertising the UART service."""
        RNS.log(f"Scanning for RNode BLE device for {self.owner}...", RNS.LOG_EXTREME)

        try:
            from pyobjus import autoclass, objc_str

            CBUUID = self._objc_classes["CBUUID"]
            service_uuid = CBUUID.UUIDWithString_(objc_str(UART_SERVICE_UUID))

            # Create the central manager with self as delegate.
            # On iOS, CBCentralManager requires a delegate that conforms to
            # CBCentralManagerDelegate. With pyobjus, we use a helper class.
            self._central_manager = _create_central_manager(self)

            # Wait for powered-on state
            deadline = time.time() + 5.0
            while time.time() < deadline:
                if self._central_manager_state == 5:  # CBManagerStatePoweredOn
                    break
                time.sleep(0.1)

            if self._central_manager_state != 5:
                RNS.log("CoreBluetooth not powered on", RNS.LOG_ERROR)
                return

            # Start scanning
            self._scan_found_event.clear()
            service_uuids = autoclass("NSArray").arrayWithObject_(service_uuid)
            self._central_manager.scanForPeripheralsWithServices_options_(
                service_uuids, None
            )

            # Wait for scan result
            found = self._scan_found_event.wait(timeout=SCAN_TIMEOUT)
            self._central_manager.stopScan()

            if not found:
                RNS.log(
                    f"No RNode BLE device found for {self.owner}",
                    RNS.LOG_EXTREME,
                )
                self._peripheral = None

        except Exception as e:
            RNS.log(f"iOS BLE scan error: {e}", RNS.LOG_ERROR)
            self._peripheral = None

    def _connect_device(self):
        """Connect to the discovered peripheral."""
        if self._peripheral is None:
            return

        RNS.log(
            f"Connecting iOS BLE device for {self.owner}...",
            RNS.LOG_DEBUG,
        )

        self.connect_job_running = True

        try:
            self._connect_event.clear()
            self._central_manager.connectPeripheral_options_(self._peripheral, None)

            connected = self._connect_event.wait(timeout=CONNECT_TIMEOUT)
            if not connected:
                RNS.log(
                    f"iOS BLE connection timeout for {self.owner}",
                    RNS.LOG_ERROR,
                )
                self._peripheral = None
                self.connect_job_running = False
                return

            # Discover services
            self._service_event.clear()
            from pyobjus import objc_str
            CBUUID = self._objc_classes["CBUUID"]
            service_uuid = CBUUID.UUIDWithString_(objc_str(UART_SERVICE_UUID))
            service_uuids = self._objc_classes["NSArray"].arrayWithObject_(service_uuid)
            self._peripheral.discoverServices_(service_uuids)

            discovered = self._service_event.wait(timeout=5.0)
            if not discovered:
                RNS.log(
                    f"iOS BLE service discovery timeout for {self.owner}",
                    RNS.LOG_ERROR,
                )
                self._disconnect()
                return

            self.connected = True
            self.device_disappeared = False

            # Update port info on the owner
            if self.owner is not None:
                name = "unknown"
                try:
                    name = self._peripheral.name().UTF8String()
                except Exception:
                    pass
                self.owner.port = f"ble://{name}"

            RNS.log(f"iOS BLE device connected for {self.owner}", RNS.LOG_DEBUG)

        except Exception as e:
            RNS.log(
                f"iOS BLE connection failed for {self.owner}: {e}",
                RNS.LOG_ERROR,
            )
            self._peripheral = None
            self.connect_job_running = False

    def _service_outbound_data(self):
        """Write queued outbound data to RNode's RX characteristic."""
        if (
            not self.connected
            or self._peripheral is None
            or self._rx_characteristic is None
        ):
            return

        if self.owner is not None and self.owner.ble_waiting():
            outbound = self.owner.get_ble_waiting(self._max_write_len)
            if outbound and len(outbound) > 0:
                try:
                    from pyobjus import autoclass

                    NSData = autoclass("NSData")
                    data = NSData.dataWithBytes_length_(outbound, len(outbound))

                    # CBCharacteristicWriteWithoutResponse = 1
                    self._peripheral.writeValue_forCharacteristic_type_(
                        data, self._rx_characteristic, 1
                    )
                except Exception as e:
                    RNS.log(
                        f"iOS BLE write error for {self.owner}: {e}",
                        RNS.LOG_ERROR,
                    )

    def _disconnect(self):
        """Gracefully disconnect from the peripheral."""
        try:
            if self._central_manager is not None and self._peripheral is not None:
                self._central_manager.cancelPeripheralConnection_(self._peripheral)
        except Exception as e:
            RNS.log(f"Error during iOS BLE disconnect: {e}", RNS.LOG_ERROR)

        self.connected = False
        self._peripheral = None
        self._rx_characteristic = None
        self._tx_characteristic = None

    # --- CBCentralManagerDelegate callbacks ---

    _central_manager_state = 0  # CBManagerStateUnknown

    def cb_central_manager_did_update_state(self, state):
        """Called when CBCentralManager state changes."""
        self._central_manager_state = state
        if state == 5:  # PoweredOn
            RNS.log("CoreBluetooth powered on", RNS.LOG_DEBUG)
        elif state == 4:  # PoweredOff
            RNS.log("CoreBluetooth powered off", RNS.LOG_WARNING)

    def cb_did_discover_peripheral(self, peripheral, advertisement_data, rssi):
        """Called when a peripheral is discovered during scan."""
        try:
            name = None
            try:
                name = peripheral.name().UTF8String()
            except Exception:
                pass

            # Filter by target criteria
            if self.target_name is not None:
                if name is None or name != self.target_name:
                    return
            elif self.target_bt_addr is not None:
                addr = peripheral.identifier().UUIDString().UTF8String()
                if addr != self.target_bt_addr:
                    return
            else:
                # Default: accept any peripheral with name starting "RNode "
                if name is None or not name.startswith("RNode "):
                    return

            RNS.log(f"Found RNode BLE device: {name}", RNS.LOG_DEBUG)
            self._peripheral = peripheral
            self._scan_found_event.set()

        except Exception as e:
            RNS.log(f"Error processing discovered BLE device: {e}", RNS.LOG_ERROR)

    def cb_did_connect_peripheral(self, peripheral):
        """Called when peripheral connection succeeds."""
        RNS.log("iOS BLE peripheral connected", RNS.LOG_DEBUG)
        self._connect_event.set()

    def cb_did_fail_to_connect_peripheral(self, peripheral, error):
        """Called when peripheral connection fails."""
        RNS.log(f"iOS BLE connection failed: {error}", RNS.LOG_ERROR)
        self._peripheral = None
        self._connect_event.set()

    def cb_did_disconnect_peripheral(self, peripheral, error):
        """Called when peripheral disconnects."""
        RNS.log(f"iOS BLE device disconnected for {self.owner}", RNS.LOG_NOTICE)
        self.connected = False
        self._peripheral = None
        self._rx_characteristic = None
        self._tx_characteristic = None
        self.device_disappeared = True

    def cb_did_discover_services(self, peripheral, error):
        """Called when service discovery completes."""
        if error is not None:
            RNS.log(f"iOS BLE service discovery error: {error}", RNS.LOG_ERROR)
            self._service_event.set()
            return

        try:
            from pyobjus import objc_str
            CBUUID = self._objc_classes["CBUUID"]

            services = peripheral.services()
            for i in range(services.count()):
                service = services.objectAtIndex_(i)
                # Discover characteristics for UART service
                rx_uuid = CBUUID.UUIDWithString_(objc_str(UART_RX_CHAR_UUID))
                tx_uuid = CBUUID.UUIDWithString_(objc_str(UART_TX_CHAR_UUID))
                char_uuids = self._objc_classes["NSArray"].arrayWithObjects_count_(
                    [rx_uuid, tx_uuid], 2
                )
                peripheral.discoverCharacteristics_forService_(char_uuids, service)
        except Exception as e:
            RNS.log(f"Error during service discovery: {e}", RNS.LOG_ERROR)
            self._service_event.set()

    def cb_did_discover_characteristics(self, peripheral, service, error):
        """Called when characteristic discovery completes."""
        if error is not None:
            RNS.log(f"iOS BLE characteristic discovery error: {error}", RNS.LOG_ERROR)
            self._service_event.set()
            return

        try:
            from pyobjus import objc_str
            CBUUID = self._objc_classes["CBUUID"]
            rx_uuid_str = UART_RX_CHAR_UUID.lower()
            tx_uuid_str = UART_TX_CHAR_UUID.lower()

            characteristics = service.characteristics()
            for i in range(characteristics.count()):
                char = characteristics.objectAtIndex_(i)
                char_uuid = char.UUID().UUIDString().UTF8String().lower()

                if char_uuid == rx_uuid_str:
                    self._rx_characteristic = char
                    RNS.log("Found RNode RX characteristic (write)", RNS.LOG_DEBUG)

                    # Get max write length
                    try:
                        self._max_write_len = peripheral.maximumWriteValueLengthForType_(1)
                        if self._max_write_len > 512:
                            self._max_write_len = 512
                    except Exception:
                        self._max_write_len = 20

                elif char_uuid == tx_uuid_str:
                    self._tx_characteristic = char
                    RNS.log("Found RNode TX characteristic (notify)", RNS.LOG_DEBUG)
                    # Subscribe to notifications
                    peripheral.setNotifyValue_forCharacteristic_(True, char)

            if self._rx_characteristic is not None and self._tx_characteristic is not None:
                RNS.log("iOS BLE UART service fully discovered", RNS.LOG_DEBUG)

            self._service_event.set()

        except Exception as e:
            RNS.log(f"Error during characteristic discovery: {e}", RNS.LOG_ERROR)
            self._service_event.set()

    def cb_did_update_value_for_characteristic(self, peripheral, characteristic, error):
        """Called when a notification arrives from RNode (TX characteristic)."""
        if error is not None:
            RNS.log(f"iOS BLE notification error: {error}", RNS.LOG_ERROR)
            return

        try:
            value = characteristic.value()
            if value is not None:
                length = value.length()
                if length > 0:
                    data = value.bytes()
                    # Convert ObjC NSData bytes to Python bytes
                    py_bytes = bytes(data[:length])
                    if self.owner is not None:
                        self.owner.ble_receive(py_bytes)
        except Exception as e:
            RNS.log(f"iOS BLE receive error: {e}", RNS.LOG_ERROR)


def _create_central_manager(connection):
    """Create a CBCentralManager with a pyobjus delegate that routes to IOSBLEConnection.

    pyobjus doesn't support Python classes directly as ObjC delegates.
    We use an ObjC helper class created via pyobjus runtime manipulation.
    The delegate methods forward calls back to the IOSBLEConnection instance.
    """
    try:
        from pyobjus import autoclass, objc_str, protocol
        from pyobjus.dylib_manager import load_framework

        # Use a CBCentralManager with a protocol-based delegate.
        # pyobjus can create ObjC delegate objects via the @protocol decorator.

        @protocol("CBCentralManagerDelegate")
        class BLEDelegate:
            @staticmethod
            def centralManagerDidUpdateState_(central):
                try:
                    state = central.state()
                    connection.cb_central_manager_did_update_state(state)
                except Exception as e:
                    RNS.log(f"BLE delegate state error: {e}", RNS.LOG_ERROR)

            @staticmethod
            def centralManager_didDiscoverPeripheral_advertisementData_RSSI_(
                central, peripheral, adv_data, rssi
            ):
                try:
                    connection.cb_did_discover_peripheral(peripheral, adv_data, rssi)
                except Exception as e:
                    RNS.log(f"BLE delegate discover error: {e}", RNS.LOG_ERROR)

            @staticmethod
            def centralManager_didConnectPeripheral_(central, peripheral):
                try:
                    # Set peripheral delegate for service/characteristic callbacks
                    peripheral.setDelegate_(BLEDelegate.peripheral_delegate)
                    connection.cb_did_connect_peripheral(peripheral)
                except Exception as e:
                    RNS.log(f"BLE delegate connect error: {e}", RNS.LOG_ERROR)

            @staticmethod
            def centralManager_didFailToConnectPeripheral_error_(
                central, peripheral, error
            ):
                try:
                    connection.cb_did_fail_to_connect_peripheral(peripheral, error)
                except Exception as e:
                    RNS.log(f"BLE delegate fail error: {e}", RNS.LOG_ERROR)

            @staticmethod
            def centralManager_didDisconnectPeripheral_error_(
                central, peripheral, error
            ):
                try:
                    connection.cb_did_disconnect_peripheral(peripheral, error)
                except Exception as e:
                    RNS.log(f"BLE delegate disconnect error: {e}", RNS.LOG_ERROR)

        @protocol("CBPeripheralDelegate")
        class BLEPeripheralDelegate:
            @staticmethod
            def peripheral_didDiscoverServices_(peripheral, error):
                try:
                    connection.cb_did_discover_services(peripheral, error)
                except Exception as e:
                    RNS.log(f"BLE peripheral delegate services error: {e}", RNS.LOG_ERROR)

            @staticmethod
            def peripheral_didDiscoverCharacteristicsForService_error_(
                peripheral, service, error
            ):
                try:
                    connection.cb_did_discover_characteristics(
                        peripheral, service, error
                    )
                except Exception as e:
                    RNS.log(f"BLE peripheral delegate chars error: {e}", RNS.LOG_ERROR)

            @staticmethod
            def peripheral_didUpdateValueForCharacteristic_error_(
                peripheral, characteristic, error
            ):
                try:
                    connection.cb_did_update_value_for_characteristic(
                        peripheral, characteristic, error
                    )
                except Exception as e:
                    RNS.log(f"BLE peripheral delegate update error: {e}", RNS.LOG_ERROR)

        # Create delegate instances
        delegate = BLEDelegate()
        peripheral_delegate = BLEPeripheralDelegate()
        BLEDelegate.peripheral_delegate = peripheral_delegate

        CBCentralManager = autoclass("CBCentralManager")
        central = CBCentralManager.alloc().initWithDelegate_queue_(delegate, None)

        # Store references to prevent garbage collection
        connection._ble_delegate = delegate
        connection._ble_peripheral_delegate = peripheral_delegate

        return central

    except Exception as e:
        RNS.log(f"Failed to create CBCentralManager: {e}", RNS.LOG_ERROR)
        return None
