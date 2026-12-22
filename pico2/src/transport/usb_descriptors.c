/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#include "transport/usb_descriptors.h"

#include <string.h>

#include "pico/unique_id.h"
#include "tusb.h"

#include "transport/protocol.h"

/* Placeholder VID/PID (OpenMoko / pid.codes test pair).
 * TODO: replace with allocated VID/PID before release. */
#ifndef HN_USB_VID
#define HN_USB_VID 0x1209
#endif
#ifndef HN_USB_PID
#define HN_USB_PID 0x0002
#endif

#define HN_USB_BCD_DEVICE 0x0100u /* 1.00 */

/* Interface numbers */
enum {
    ITF_NUM_VENDOR = 0,
    ITF_NUM_CDC0 = 1,
    ITF_NUM_CDC0_DATA = 2,
    ITF_NUM_CDC1 = 3,
    ITF_NUM_CDC1_DATA = 4,
    ITF_NUM_TOTAL = 5,
};

/* String descriptor indices */
enum {
    STRID_LANGID = 0,
    STRID_MANUFACTURER,
    STRID_PRODUCT,
    STRID_SERIAL,
    STRID_UART0,
    STRID_UART1,
    STRID_COUNT,
};

static char s_serial[2 * PICO_UNIQUE_BOARD_ID_SIZE_BYTES + 1];

void hn_usb_descriptors_init(void) {
    pico_get_unique_board_id_string(s_serial, sizeof(s_serial));
}

/*--------------------------------------------------------------------+
 * Device descriptor
 *--------------------------------------------------------------------*/
static tusb_desc_device_t const s_desc_device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0201, /* 2.01 required for BOS / MS OS 2.0 */
    .bDeviceClass = TUSB_CLASS_MISC,
    .bDeviceSubClass = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = HN_USB_VID,
    .idProduct = HN_USB_PID,
    .bcdDevice = HN_USB_BCD_DEVICE,
    .iManufacturer = STRID_MANUFACTURER,
    .iProduct = STRID_PRODUCT,
    .iSerialNumber = STRID_SERIAL,
    .bNumConfigurations = 1,
};

TU_VERIFY_STATIC(sizeof(tusb_desc_device_t) == 18, "device descriptor size mismatch");

uint8_t const *tud_descriptor_device_cb(void) {
    return (uint8_t const *)&s_desc_device;
}

/*--------------------------------------------------------------------+
 * Configuration descriptor
 *--------------------------------------------------------------------*/
#define HN_VENDOR_DESC_LEN 37u /* interface (9) + 4 * endpoint (7) */
#define HN_CDC_DESC_LEN    66u

/* CDC ACM descriptor block. Unlike TUD_CDC_DESCRIPTOR() this puts the
 * interface string on both the control and data interfaces so hosts can
 * locate "HW_NERVE UART0/1" regardless of which interface they inspect. */
#define HN_CDC_DESCRIPTOR(itfnum, stridx, ep_notif, epout, epin, epsize) \
    8, TUSB_DESC_INTERFACE_ASSOCIATION, (itfnum), 2,                      \
       TUSB_CLASS_CDC, CDC_COMM_SUBCLASS_ABSTRACT_CONTROL_MODEL,         \
       CDC_COMM_PROTOCOL_NONE, 0,                                        \
    9, TUSB_DESC_INTERFACE, (itfnum), 0, 1, TUSB_CLASS_CDC,              \
       CDC_COMM_SUBCLASS_ABSTRACT_CONTROL_MODEL, CDC_COMM_PROTOCOL_NONE, \
       (stridx),                                                         \
    5, TUSB_DESC_CS_INTERFACE, CDC_FUNC_DESC_HEADER,                     \
       U16_TO_U8S_LE(0x0120),                                            \
    5, TUSB_DESC_CS_INTERFACE, CDC_FUNC_DESC_CALL_MANAGEMENT, 0,         \
       (uint8_t)((itfnum) + 1),                                          \
    4, TUSB_DESC_CS_INTERFACE, CDC_FUNC_DESC_ABSTRACT_CONTROL_MANAGEMENT, 6, \
    5, TUSB_DESC_CS_INTERFACE, CDC_FUNC_DESC_UNION, (itfnum),            \
       (uint8_t)((itfnum) + 1),                                          \
    7, TUSB_DESC_ENDPOINT, (ep_notif), TUSB_XFER_INTERRUPT,              \
       U16_TO_U8S_LE(8), 16,                                             \
    9, TUSB_DESC_INTERFACE, (uint8_t)((itfnum) + 1), 0, 2,               \
       TUSB_CLASS_CDC_DATA, 0, 0, (stridx),                              \
    7, TUSB_DESC_ENDPOINT, (epout), TUSB_XFER_BULK,                      \
       U16_TO_U8S_LE(epsize), 0,                                         \
    7, TUSB_DESC_ENDPOINT, (epin), TUSB_XFER_BULK,                       \
       U16_TO_U8S_LE(epsize), 0

#define HN_CONFIG_TOTAL_LEN \
    (TUD_CONFIG_DESC_LEN + HN_VENDOR_DESC_LEN + 2u * HN_CDC_DESC_LEN)

/* CDC endpoint allocation (Vendor uses 0x01/0x02/0x81/0x82) */
#define EPNUM_CDC0_NOTIF 0x83
#define EPNUM_CDC0_OUT   0x04
#define EPNUM_CDC0_IN    0x84
#define EPNUM_CDC1_NOTIF 0x85
#define EPNUM_CDC1_OUT   0x06
#define EPNUM_CDC1_IN    0x86

static uint8_t const s_desc_configuration[] = {
    /* Config number, interface count, string index, total length, attributes, power (mA) */
    TUD_CONFIG_DESCRIPTOR(1, ITF_NUM_TOTAL, 0, HN_CONFIG_TOTAL_LEN, 0x00, 500),

    /* Interface 0: vendor specific, 4 bulk endpoints */
    9, TUSB_DESC_INTERFACE, ITF_NUM_VENDOR, 0, 4,
       TUSB_CLASS_VENDOR_SPECIFIC, 0, 0, 0,
    7, TUSB_DESC_ENDPOINT, HN_EP_CMD_OUT, TUSB_XFER_BULK,
       U16_TO_U8S_LE(HN_EP_SIZE), 0,
    7, TUSB_DESC_ENDPOINT, HN_EP_DATA_OUT, TUSB_XFER_BULK,
       U16_TO_U8S_LE(HN_EP_SIZE), 0,
    7, TUSB_DESC_ENDPOINT, HN_EP_RESP_IN, TUSB_XFER_BULK,
       U16_TO_U8S_LE(HN_EP_SIZE), 0,
    7, TUSB_DESC_ENDPOINT, HN_EP_STREAM_IN, TUSB_XFER_BULK,
       U16_TO_U8S_LE(HN_EP_SIZE), 0,

    /* Interface 1/2: CDC0 -> UART0 */
    HN_CDC_DESCRIPTOR(ITF_NUM_CDC0, STRID_UART0,
                      EPNUM_CDC0_NOTIF, EPNUM_CDC0_OUT, EPNUM_CDC0_IN, 64),

    /* Interface 3/4: CDC1 -> UART1 */
    HN_CDC_DESCRIPTOR(ITF_NUM_CDC1, STRID_UART1,
                      EPNUM_CDC1_NOTIF, EPNUM_CDC1_OUT, EPNUM_CDC1_IN, 64),
};

TU_VERIFY_STATIC(sizeof(s_desc_configuration) == HN_CONFIG_TOTAL_LEN,
                 "configuration descriptor size mismatch");

uint8_t const *tud_descriptor_configuration_cb(uint8_t index) {
    (void)index;
    return s_desc_configuration;
}

/*--------------------------------------------------------------------+
 * BOS + Microsoft OS 2.0 descriptors (auto-bind WinUSB on interface 0)
 *--------------------------------------------------------------------*/
#define VENDOR_REQUEST_MICROSOFT 0x01u
/* WINUSB compatible ID (20) + DeviceInterfaceGUIDs registry property (132) */
#define MS_OS_20_DESC_LEN        0xB2u

/* Hosts can locate the vendor interface by this device interface GUID. */
#define HN_USB_INTERFACE_GUID L"{A7E3C1D2-5B4F-4E6A-9C8D-1F2E3D4C5B6A}"

static uint8_t const s_desc_bos[] = {
    /* total length, number of device capabilities */
    TUD_BOS_DESCRIPTOR(TUD_BOS_DESC_LEN + TUD_BOS_MICROSOFT_OS_DESC_LEN, 1),
    /* MS OS 2.0 platform capability: descriptor set length, vendor code */
    TUD_BOS_MS_OS_20_DESCRIPTOR(MS_OS_20_DESC_LEN, VENDOR_REQUEST_MICROSOFT),
};

uint8_t const *tud_descriptor_bos_cb(void) {
    return s_desc_bos;
}

static uint8_t const s_desc_ms_os_20[] = {
    /* Set header: length, type, Windows version, total length */
    U16_TO_U8S_LE(0x000A), U16_TO_U8S_LE(MS_OS_20_SET_HEADER_DESCRIPTOR),
    U32_TO_U8S_LE(0x06030000), U16_TO_U8S_LE(MS_OS_20_DESC_LEN),

    /* Configuration subset header: length, type, config index, reserved, total length */
    U16_TO_U8S_LE(0x0008), U16_TO_U8S_LE(MS_OS_20_SUBSET_HEADER_CONFIGURATION),
    0, 0, U16_TO_U8S_LE(MS_OS_20_DESC_LEN - 0x0A),

    /* Function subset header: length, type, first interface, reserved, subset length */
    U16_TO_U8S_LE(0x0008), U16_TO_U8S_LE(MS_OS_20_SUBSET_HEADER_FUNCTION),
    ITF_NUM_VENDOR, 0, U16_TO_U8S_LE(MS_OS_20_DESC_LEN - 0x0A - 0x08),

    /* Compatible ID: "WINUSB" */
    U16_TO_U8S_LE(0x0014), U16_TO_U8S_LE(MS_OS_20_FEATURE_COMPATBLE_ID),
    'W', 'I', 'N', 'U', 'S', 'B', 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,

    /* Registry property: DeviceInterfaceGUIDs = HN_USB_INTERFACE_GUID */
    U16_TO_U8S_LE(MS_OS_20_DESC_LEN - 0x0A - 0x08 - 0x08 - 0x14),
    U16_TO_U8S_LE(MS_OS_20_FEATURE_REG_PROPERTY),
    U16_TO_U8S_LE(0x0007), /* REG_MULTI_SZ */
    U16_TO_U8S_LE(0x002A), /* "DeviceInterfaceGUIDs\0" (21 UTF-16 units) */
    'D', 0x00, 'e', 0x00, 'v', 0x00, 'i', 0x00, 'c', 0x00, 'e', 0x00,
    'I', 0x00, 'n', 0x00, 't', 0x00, 'e', 0x00, 'r', 0x00, 'f', 0x00,
    'a', 0x00, 'c', 0x00, 'e', 0x00, 'G', 0x00, 'U', 0x00, 'I', 0x00,
    'D', 0x00, 's', 0x00, 0x00, 0x00,
    U16_TO_U8S_LE(0x0050), /* 40 UTF-16 units incl. double NUL */
#define HN_GUID_CH(c) (uint8_t)(c), 0x00
    HN_GUID_CH('{'),
    HN_GUID_CH('A'), HN_GUID_CH('7'), HN_GUID_CH('E'), HN_GUID_CH('3'),
    HN_GUID_CH('C'), HN_GUID_CH('1'), HN_GUID_CH('D'), HN_GUID_CH('2'),
    HN_GUID_CH('-'),
    HN_GUID_CH('5'), HN_GUID_CH('B'), HN_GUID_CH('4'), HN_GUID_CH('F'),
    HN_GUID_CH('-'),
    HN_GUID_CH('4'), HN_GUID_CH('E'), HN_GUID_CH('6'), HN_GUID_CH('A'),
    HN_GUID_CH('-'),
    HN_GUID_CH('9'), HN_GUID_CH('C'), HN_GUID_CH('8'), HN_GUID_CH('D'),
    HN_GUID_CH('-'),
    HN_GUID_CH('1'), HN_GUID_CH('F'), HN_GUID_CH('2'), HN_GUID_CH('E'),
    HN_GUID_CH('3'), HN_GUID_CH('D'), HN_GUID_CH('4'), HN_GUID_CH('C'),
    HN_GUID_CH('5'), HN_GUID_CH('B'), HN_GUID_CH('6'), HN_GUID_CH('A'),
    HN_GUID_CH('}'),
    0x00, 0x00, 0x00, 0x00,
#undef HN_GUID_CH
};

TU_VERIFY_STATIC(sizeof(s_desc_ms_os_20) == MS_OS_20_DESC_LEN,
                 "MS OS 2.0 descriptor size mismatch");

bool tud_vendor_control_xfer_cb(uint8_t rhport, uint8_t stage,
                                tusb_control_request_t const *request) {
    if (stage != CONTROL_STAGE_SETUP) {
        return true;
    }
    if (request->bmRequestType_bit.type == TUSB_REQ_TYPE_VENDOR &&
        request->bRequest == VENDOR_REQUEST_MICROSOFT &&
        request->wIndex == 7) {
        uint16_t total_len;
        memcpy(&total_len, &s_desc_ms_os_20[8], sizeof(total_len));
        return tud_control_xfer(rhport, request, (void *)(uintptr_t)s_desc_ms_os_20, total_len);
    }
    return false;
}

/*--------------------------------------------------------------------+
 * String descriptors
 *--------------------------------------------------------------------*/
static char const *const s_string_desc[STRID_COUNT] = {
    NULL,
    "HW Nerve",
    "HW Nerve Probe",
    s_serial,
    "HW_NERVE UART0",
    "HW_NERVE UART1",
};

uint16_t const *tud_descriptor_string_cb(uint8_t index, uint16_t langid) {
    (void)langid;
    static uint16_t desc_str[1 + 32]; /* header + up to 32 UTF-16 code units */
    uint8_t chr_count;

    if (index == 0) {
        desc_str[1] = 0x0409; /* English (US) */
        chr_count = 1;
    } else {
        if (index >= STRID_COUNT) {
            return NULL;
        }
        const char *str = s_string_desc[index];
        size_t len = strlen(str);
        if (len > 32) {
            len = 32;
        }
        chr_count = (uint8_t)len;
        for (uint8_t i = 0; i < chr_count; i++) {
            desc_str[1 + i] = (uint16_t)(uint8_t)str[i];
        }
    }

    desc_str[0] = (uint16_t)(((uint16_t)TUSB_DESC_STRING << 8) | (2u * chr_count + 2u));
    return desc_str;
}
