package scd4x

import (
	"bytes"
	"errors"
	"math"
	"testing"
	"time"
)

type fakeBus struct {
	written  [][]byte
	response []byte
}

func (f *fakeBus) Write(p []byte) error {
	f.written = append(f.written, append([]byte(nil), p...))
	return nil
}

func (f *fakeBus) Read(p []byte) error {
	copy(p, f.response)
	return nil
}

func newTestSensor(bus Bus) *Sensor {
	return &Sensor{bus: bus, sleep: func(time.Duration) {}}
}

func TestCRC8(t *testing.T) {
	if got := CRC8([]byte{0xbe, 0xef}); got != 0x92 {
		t.Fatalf("CRC8(0xbeef) = %#02x, want 0x92", got)
	}
}

func TestReadDatasheetExample(t *testing.T) {
	bus := &fakeBus{response: []byte{0x01, 0xf4, 0x33, 0x66, 0x67, 0xa2, 0x5e, 0xb9, 0x3c}}
	m, err := newTestSensor(bus).Read()
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(bus.written[0], []byte{0xec, 0x05}) {
		t.Errorf("command = % x, want ec 05", bus.written[0])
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

func TestReadRejectsBadCRC(t *testing.T) {
	bus := &fakeBus{response: []byte{0x01, 0xf4, 0x00, 0x66, 0x67, 0xa2, 0x5e, 0xb9, 0x3c}}
	if _, err := newTestSensor(bus).Read(); !errors.Is(err, ErrCRC) {
		t.Fatalf("err = %v, want ErrCRC", err)
	}
}

func TestDataReady(t *testing.T) {
	cases := []struct {
		word uint16
		want bool
	}{
		{0x8000, false},
		{0x8006, true},
	}
	for _, c := range cases {
		hi, lo := byte(c.word>>8), byte(c.word)
		bus := &fakeBus{response: []byte{hi, lo, CRC8([]byte{hi, lo})}}
		got, err := newTestSensor(bus).DataReady()
		if err != nil {
			t.Fatal(err)
		}
		if got != c.want {
			t.Errorf("DataReady(%#04x) = %v, want %v", c.word, got, c.want)
		}
	}
}
