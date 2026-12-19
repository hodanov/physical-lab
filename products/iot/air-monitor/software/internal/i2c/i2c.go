// Package i2c opens a Linux i2c-dev bus for one device.
package i2c

import (
	"fmt"
	"io"
	"os"
)

// Device is an open connection to one device on an I2C bus.
type Device struct {
	f *os.File
}

// Write sends p to the device.
func (d *Device) Write(p []byte) error {
	n, err := d.f.Write(p)
	if err != nil {
		return err
	}
	if n != len(p) {
		return fmt.Errorf("i2c: short write (%d of %d bytes)", n, len(p))
	}
	return nil
}

// Read fills p from the device.
func (d *Device) Read(p []byte) error {
	_, err := io.ReadFull(d.f, p)
	return err
}

// Close closes the bus.
func (d *Device) Close() error {
	return d.f.Close()
}
