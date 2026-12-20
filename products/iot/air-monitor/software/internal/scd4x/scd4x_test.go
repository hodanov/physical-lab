package scd4x

import (
	"bytes"
	"errors"
	"math"
	"testing"
	"time"
)

var errBus = errors.New("bus error")

// fakeBus records writes and returns a scripted response or error.
type fakeBus struct {
	written  [][]byte
	response []byte
	writeErr error
	readErr  error
}

func (f *fakeBus) Write(p []byte) error {
	f.written = append(f.written, append([]byte(nil), p...))
	return f.writeErr
}

func (f *fakeBus) Read(p []byte) error {
	if f.readErr != nil {
		return f.readErr
	}
	copy(p, f.response)
	return nil
}

// newTestSensor returns a Sensor that records its sleeps instead of waiting.
func newTestSensor(bus Bus) (*Sensor, *[]time.Duration) {
	var slept []time.Duration
	s := New(bus)
	s.sleep = func(d time.Duration) { slept = append(slept, d) }
	return s, &slept
}

// word returns a data word followed by its CRC, as the sensor sends it.
func word(w uint16) []byte {
	b := []byte{byte(w >> 8), byte(w & 0xff)}
	return append(b, CRC8(b))
}

func TestCRC8(t *testing.T) {
	if got := CRC8([]byte{0xbe, 0xef}); got != 0x92 {
		t.Fatalf("CRC8(0xbeef) = %#02x, want 0x92", got)
	}
}

func TestCommandsSendTheirCode(t *testing.T) {
	tests := []struct {
		name      string
		call      func(*Sensor) error
		wantBytes []byte
		wantSleep []time.Duration
	}{
		{"StartPeriodic", (*Sensor).StartPeriodic, []byte{0x21, 0xb1}, nil},
		{"StopPeriodic", (*Sensor).StopPeriodic, []byte{0x3f, 0x86}, []time.Duration{500 * time.Millisecond}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			bus := &fakeBus{}
			s, slept := newTestSensor(bus)
			if err := tt.call(s); err != nil {
				t.Fatal(err)
			}
			if len(bus.written) != 1 || !bytes.Equal(bus.written[0], tt.wantBytes) {
				t.Errorf("written = % x, want one write of % x", bus.written, tt.wantBytes)
			}
			if len(*slept) != len(tt.wantSleep) || (len(tt.wantSleep) > 0 && (*slept)[0] != tt.wantSleep[0]) {
				t.Errorf("slept = %v, want %v", *slept, tt.wantSleep)
			}
		})
	}
}

func TestCommandsReturnWriteErrors(t *testing.T) {
	tests := []struct {
		name string
		call func(*Sensor) error
	}{
		{"StartPeriodic", (*Sensor).StartPeriodic},
		{"StopPeriodic", (*Sensor).StopPeriodic},
		{"DataReady", func(s *Sensor) error { _, err := s.DataReady(); return err }},
		{"Read", func(s *Sensor) error { _, err := s.Read(); return err }},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			s, slept := newTestSensor(&fakeBus{writeErr: errBus})
			if err := tt.call(s); !errors.Is(err, errBus) {
				t.Errorf("err = %v, want it to wrap %v", err, errBus)
			}
			if len(*slept) != 0 {
				t.Errorf("slept %v after a failed write, want no wait", *slept)
			}
		})
	}
}

func TestReadDatasheetExample(t *testing.T) {
	bus := &fakeBus{response: []byte{0x01, 0xf4, 0x33, 0x66, 0x67, 0xa2, 0x5e, 0xb9, 0x3c}}
	s, slept := newTestSensor(bus)
	m, err := s.Read()
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(bus.written[0], []byte{0xec, 0x05}) {
		t.Errorf("command = % x, want ec 05", bus.written[0])
	}
	if len(*slept) != 1 || (*slept)[0] != time.Millisecond {
		t.Errorf("slept = %v, want [1ms] before reading", *slept)
	}
	if m.CO2 != 500 {
		t.Errorf("CO2 = %d, want 500", m.CO2)
	}
	if math.Abs(m.Temperature-25) > 0.01 {
		t.Errorf("Temperature = %.3f, want 25", m.Temperature)
	}
	if math.Abs(m.Humidity-37) > 0.01 {
		t.Errorf("Humidity = %.3f, want 37", m.Humidity)
	}
}

func TestReadErrors(t *testing.T) {
	good := append(append(word(500), word(0x6667)...), word(0x5eb9)...)
	tests := []struct {
		name    string
		bus     *fakeBus
		wantErr error
	}{
		{"read fails", &fakeBus{readErr: errBus}, errBus},
		{"bad CRC in CO2 word", &fakeBus{response: corrupt(good, 2)}, ErrCRC},
		{"bad CRC in temperature word", &fakeBus{response: corrupt(good, 5)}, ErrCRC},
		{"bad CRC in humidity word", &fakeBus{response: corrupt(good, 8)}, ErrCRC},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			s, _ := newTestSensor(tt.bus)
			if _, err := s.Read(); !errors.Is(err, tt.wantErr) {
				t.Errorf("Read() err = %v, want %v", err, tt.wantErr)
			}
		})
	}
}

// corrupt returns a copy of b with the byte at i flipped.
func corrupt(b []byte, i int) []byte {
	c := append([]byte(nil), b...)
	c[i] ^= 0xff
	return c
}

func TestDataReady(t *testing.T) {
	tests := []struct {
		name    string
		bus     *fakeBus
		want    bool
		wantErr error
	}{
		{"no data (lower 11 bits clear)", &fakeBus{response: word(0x8000)}, false, nil},
		{"data ready", &fakeBus{response: word(0x8006)}, true, nil},
		{"only the top bit of the mask", &fakeBus{response: word(0x0400)}, true, nil},
		{"bad CRC", &fakeBus{response: corrupt(word(0x8006), 2)}, false, ErrCRC},
		{"read fails", &fakeBus{readErr: errBus}, false, errBus},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			s, _ := newTestSensor(tt.bus)
			got, err := s.DataReady()
			if !errors.Is(err, tt.wantErr) {
				t.Fatalf("DataReady() err = %v, want %v", err, tt.wantErr)
			}
			if got != tt.want {
				t.Errorf("DataReady() = %v, want %v", got, tt.want)
			}
			if !bytes.Equal(tt.bus.written[0], []byte{0xe4, 0xb8}) {
				t.Errorf("command = % x, want e4 b8", tt.bus.written[0])
			}
		})
	}
}
