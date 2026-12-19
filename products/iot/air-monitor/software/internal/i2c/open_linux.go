//go:build linux

package i2c

import (
	"fmt"
	"os"
	"syscall"
)

// i2cSlave is the I2C_SLAVE ioctl request from linux/i2c-dev.h.
const i2cSlave = 0x0703

// Open opens the bus at path (for example /dev/i2c-1) and selects the
// device at the 7-bit address addr.
func Open(path string, addr uint16) (*Device, error) {
	f, err := os.OpenFile(path, os.O_RDWR, 0)
	if err != nil {
		return nil, err
	}
	if _, _, errno := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), i2cSlave, uintptr(addr)); errno != 0 {
		_ = f.Close()
		return nil, fmt.Errorf("i2c: select address %#02x on %s: %w", addr, path, errno)
	}
	return &Device{f: f}, nil
}
