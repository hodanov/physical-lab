//go:build !linux

package i2c

import "errors"

// Open is only supported on Linux, where i2c-dev exists.
func Open(path string, addr uint16) (*Device, error) {
	return nil, errors.New("i2c: only supported on linux")
}
