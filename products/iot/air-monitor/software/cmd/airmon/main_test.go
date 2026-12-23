package main

import (
	"bytes"
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/hodanov/physical-lab/products/iot/air-monitor/software/internal/scd4x"
)

var errBus = errors.New("bus error")

// fakeSensor records the calls the monitor makes and returns scripted
// results.
type fakeSensor struct {
	calls    []string
	ready    []bool // DataReady results, one per call; then false
	readings []scd4x.Measurement

	startErr  error
	stopErrs  []error // StopPeriodic results, one per call; then nil
	readyErr  error
	readErr   error
	afterRead func() // called after each successful Read
}

func (f *fakeSensor) StartPeriodic() error {
	f.calls = append(f.calls, "start")
	return f.startErr
}

func (f *fakeSensor) StopPeriodic() error {
	f.calls = append(f.calls, "stop")
	if len(f.stopErrs) == 0 {
		return nil
	}
	err := f.stopErrs[0]
	f.stopErrs = f.stopErrs[1:]
	return err
}

func (f *fakeSensor) DataReady() (bool, error) {
	f.calls = append(f.calls, "ready")
	if f.readyErr != nil {
		return false, f.readyErr
	}
	if len(f.ready) == 0 {
		return false, nil
	}
	r := f.ready[0]
	f.ready = f.ready[1:]
	return r, nil
}

func (f *fakeSensor) Read() (scd4x.Measurement, error) {
	f.calls = append(f.calls, "read")
	if f.readErr != nil {
		return scd4x.Measurement{}, f.readErr
	}
	m := f.readings[0]
	f.readings = f.readings[1:]
	if f.afterRead != nil {
		f.afterRead()
	}
	return m, nil
}

func ignoreReading(time.Time, scd4x.Measurement) {}

var fixedNow = func() time.Time {
	return time.Date(2026, 12, 20, 9, 30, 0, 0, time.UTC)
}

// ticks returns a channel that delivers n ticks and then stays open, so the
// loop only ends through ctx or an error.
func ticks(n int) <-chan time.Time {
	ch := make(chan time.Time, n)
	for range n {
		ch <- time.Time{}
	}
	return ch
}

func TestMonitorPrintsReadingsAndStopsOnCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	s := &fakeSensor{
		ready: []bool{false, true, true},
		readings: []scd4x.Measurement{
			{CO2: 612, Temperature: 23.4, Humidity: 45.1},
			{CO2: 1200, Temperature: 24, Humidity: 50},
		},
	}
	reads := 0
	s.afterRead = func() {
		reads++
		if reads == 2 {
			cancel()
		}
	}
	var out bytes.Buffer

	err := monitor(ctx, s, ticks(3), fixedNow, readingHandler(true, &out, &metrics{}))
	if err != nil {
		t.Fatalf("monitor() = %v, want nil", err)
	}

	want := []string{"stop", "start", "ready", "ready", "read", "ready", "read", "stop"}
	if strings.Join(s.calls, ",") != strings.Join(want, ",") {
		t.Errorf("calls = %v, want %v", s.calls, want)
	}
	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 2 {
		t.Fatalf("got %d lines, want 2:\n%s", len(lines), out.String())
	}
	if strings.Contains(lines[0], "換気") {
		t.Errorf("612 ppm line has a ventilation hint: %q", lines[0])
	}
	if !strings.Contains(lines[1], "CO2 1200 ppm") || !strings.HasSuffix(lines[1], "換気して!") {
		t.Errorf("1200 ppm line = %q, want CO2 and a ventilation hint", lines[1])
	}
}

func TestMonitorStopsSensorWhenCancelledBeforeAnyReading(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	s := &fakeSensor{}

	if err := monitor(ctx, s, ticks(0), fixedNow, ignoreReading); err != nil {
		t.Fatalf("monitor() = %v, want nil", err)
	}
	want := []string{"stop", "start", "stop"}
	if strings.Join(s.calls, ",") != strings.Join(want, ",") {
		t.Errorf("calls = %v, want %v", s.calls, want)
	}
}

func TestMonitorErrors(t *testing.T) {
	errStop := errors.New("stop failed")
	tests := []struct {
		name      string
		sensor    *fakeSensor
		wantErrs  []error
		wantCalls []string
	}{
		{
			name:      "initial stop fails",
			sensor:    &fakeSensor{stopErrs: []error{errBus}},
			wantErrs:  []error{errBus},
			wantCalls: []string{"stop"},
		},
		{
			name:      "start fails",
			sensor:    &fakeSensor{startErr: errBus},
			wantErrs:  []error{errBus},
			wantCalls: []string{"stop", "start"},
		},
		{
			name:      "data ready fails and sensor is still stopped",
			sensor:    &fakeSensor{readyErr: errBus},
			wantErrs:  []error{errBus},
			wantCalls: []string{"stop", "start", "ready", "stop"},
		},
		{
			name:      "read fails and sensor is still stopped",
			sensor:    &fakeSensor{ready: []bool{true}, readErr: errBus},
			wantErrs:  []error{errBus},
			wantCalls: []string{"stop", "start", "ready", "read", "stop"},
		},
		{
			name:      "final stop fails after a read error",
			sensor:    &fakeSensor{ready: []bool{true}, readErr: errBus, stopErrs: []error{nil, errStop}},
			wantErrs:  []error{errBus, errStop},
			wantCalls: []string{"stop", "start", "ready", "read", "stop"},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			err := monitor(context.Background(), tt.sensor, ticks(1), fixedNow, ignoreReading)
			for _, want := range tt.wantErrs {
				if !errors.Is(err, want) {
					t.Errorf("monitor() = %v, want it to wrap %v", err, want)
				}
			}
			if strings.Join(tt.sensor.calls, ",") != strings.Join(tt.wantCalls, ",") {
				t.Errorf("calls = %v, want %v", tt.sensor.calls, tt.wantCalls)
			}
		})
	}
}

func TestMonitorReportsStopErrorAfterCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	errStop := errors.New("stop failed")
	s := &fakeSensor{stopErrs: []error{nil, errStop}}

	if err := monitor(ctx, s, ticks(0), fixedNow, ignoreReading); !errors.Is(err, errStop) {
		t.Fatalf("monitor() = %v, want %v", err, errStop)
	}
}

func TestFormatReading(t *testing.T) {
	tests := []struct {
		co2      uint16
		wantHint bool
	}{
		{999, false},
		{1000, true},
	}
	for _, tt := range tests {
		got := formatReading(fixedNow(), scd4x.Measurement{CO2: tt.co2, Temperature: 21.04, Humidity: 40.06})
		if !strings.HasPrefix(got, "2026-12-20 09:30:00  CO2 ") {
			t.Errorf("formatReading(%d) = %q, want a timestamp prefix", tt.co2, got)
		}
		if !strings.Contains(got, "21.0 °C") || !strings.Contains(got, "40.1 %RH") {
			t.Errorf("formatReading(%d) = %q, want temperature and humidity", tt.co2, got)
		}
		if hint := strings.HasSuffix(got, "換気して!"); hint != tt.wantHint {
			t.Errorf("formatReading(%d) hint = %v, want %v", tt.co2, hint, tt.wantHint)
		}
	}
}

func TestRealMainBadFlag(t *testing.T) {
	var stderr bytes.Buffer
	if code := realMain([]string{"-nope"}, &bytes.Buffer{}, &stderr); code != 2 {
		t.Errorf("realMain(-nope) = %d, want 2", code)
	}
	if !strings.Contains(stderr.String(), "-nope") {
		t.Errorf("stderr = %q, want it to name the bad flag", stderr.String())
	}
}

func TestRealMainMissingBus(t *testing.T) {
	var stderr bytes.Buffer
	bus := t.TempDir() + "/no-such-i2c"
	if code := realMain([]string{"-bus", bus}, &bytes.Buffer{}, &stderr); code != 1 {
		t.Errorf("realMain(-bus missing) = %d, want 1", code)
	}
	if !strings.HasPrefix(stderr.String(), "airmon: ") {
		t.Errorf("stderr = %q, want an airmon: error", stderr.String())
	}
}
