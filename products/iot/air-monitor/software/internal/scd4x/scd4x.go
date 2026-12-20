// Package scd4x talks to a Sensirion SCD40/SCD41 CO2 sensor over I2C.
//
// Only the commands that a periodic-measurement monitor needs are
// implemented. Command codes and conversions follow the SCD4x datasheet.
package scd4x

import (
	"encoding/binary"
	"errors"
	"fmt"
	"time"
)

// Address is the fixed 7-bit I2C address of the SCD4x.
const Address = 0x62

const (
	cmdStartPeriodicMeasurement = 0x21b1
	cmdStopPeriodicMeasurement  = 0x3f86
	cmdReadMeasurement          = 0xec05
	cmdGetDataReadyStatus       = 0xe4b8
)

// Bus is a byte-level I2C connection to one device.
type Bus interface {
	Write(p []byte) error
	Read(p []byte) error
}

// Measurement is one reading from the sensor.
type Measurement struct {
	CO2         uint16  // ppm
	Temperature float64 // degrees Celsius
	Humidity    float64 // percent relative humidity
}

// ErrCRC reports a checksum mismatch in data read from the sensor.
var ErrCRC = errors.New("scd4x: crc mismatch")

// Sensor is an SCD4x on a Bus.
type Sensor struct {
	bus   Bus
	sleep func(time.Duration)
}

// New returns a Sensor that uses bus.
func New(bus Bus) *Sensor {
	return &Sensor{bus: bus, sleep: time.Sleep}
}

// StartPeriodic starts periodic measurement. The sensor then produces a new
// reading every 5 seconds.
func (s *Sensor) StartPeriodic() error {
	return s.command(cmdStartPeriodicMeasurement)
}

// StopPeriodic stops periodic measurement. The sensor accepts other commands
// only after this returns.
func (s *Sensor) StopPeriodic() error {
	if err := s.command(cmdStopPeriodicMeasurement); err != nil {
		return err
	}
	s.sleep(500 * time.Millisecond)
	return nil
}

// DataReady reports whether a new reading is waiting to be read.
func (s *Sensor) DataReady() (bool, error) {
	words, err := s.query(cmdGetDataReadyStatus, 1)
	if err != nil {
		return false, err
	}
	return words[0]&0x07ff != 0, nil
}

// Read reads the latest measurement. Call it only when DataReady is true.
func (s *Sensor) Read() (Measurement, error) {
	words, err := s.query(cmdReadMeasurement, 3)
	if err != nil {
		return Measurement{}, err
	}
	return Measurement{
		CO2:         words[0],
		Temperature: -45 + 175*float64(words[1])/65536,
		Humidity:    100 * float64(words[2]) / 65536,
	}, nil
}

func (s *Sensor) command(code uint16) error {
	if err := s.bus.Write(binary.BigEndian.AppendUint16(nil, code)); err != nil {
		return fmt.Errorf("scd4x: command %#04x: %w", code, err)
	}
	return nil
}

// query sends a read command and returns n data words after checking each
// word's CRC.
func (s *Sensor) query(code uint16, n int) ([]uint16, error) {
	if err := s.command(code); err != nil {
		return nil, err
	}
	s.sleep(time.Millisecond)
	buf := make([]byte, 3*n)
	if err := s.bus.Read(buf); err != nil {
		return nil, fmt.Errorf("scd4x: read %#04x: %w", code, err)
	}
	words := make([]uint16, n)
	for i := range n {
		chunk := buf[3*i : 3*i+3]
		if CRC8(chunk[:2]) != chunk[2] {
			return nil, fmt.Errorf("%w in word %d of %#04x", ErrCRC, i, code)
		}
		words[i] = uint16(chunk[0])<<8 | uint16(chunk[1])
	}
	return words, nil
}

// CRC8 is the Sensirion checksum: polynomial 0x31, initial value 0xff.
func CRC8(data []byte) byte {
	crc := byte(0xff)
	for _, b := range data {
		crc ^= b
		for range 8 {
			if crc&0x80 != 0 {
				crc = crc<<1 ^ 0x31
			} else {
				crc <<= 1
			}
		}
	}
	return crc
}
