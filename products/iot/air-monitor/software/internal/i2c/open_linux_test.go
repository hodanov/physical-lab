//go:build linux

package i2c

import (
	"errors"
	"syscall"
	"testing"
)

// /dev/null opens but is not an i2c-dev device, so selecting the address
// must fail and Open must not leak the file.
func TestOpenNotAnI2CDevice(t *testing.T) {
	_, err := Open("/dev/null", 0x62)
	if !errors.Is(err, syscall.ENOTTY) {
		t.Fatalf("Open(/dev/null) = %v, want ENOTTY", err)
	}
}
