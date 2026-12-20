// Command airmon prints CO2, temperature, and humidity from an SCD4x sensor.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/hodanov/physical-lab/products/iot/air-monitor/software/internal/i2c"
	"github.com/hodanov/physical-lab/products/iot/air-monitor/software/internal/scd4x"
)

// ventilateAt is the CO2 level (ppm) at which the room needs fresh air.
const ventilateAt = 1000

// pollInterval is how often the loop asks the sensor for a new reading. The
// sensor itself produces one every 5 seconds.
const pollInterval = time.Second

// sensor is the part of *scd4x.Sensor that the monitor loop uses.
type sensor interface {
	StartPeriodic() error
	StopPeriodic() error
	DataReady() (bool, error)
	Read() (scd4x.Measurement, error)
}

func main() {
	os.Exit(realMain(os.Args[1:], os.Stdout, os.Stderr))
}

// realMain returns the exit code, so that deferred cleanup runs before
// main calls os.Exit.
func realMain(args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("airmon", flag.ContinueOnError)
	flags.SetOutput(stderr)
	bus := flags.String("bus", "/dev/i2c-1", "I2C bus device")
	if err := flags.Parse(args); err != nil {
		return 2
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	if err := run(ctx, *bus, stdout); err != nil {
		fmt.Fprintln(stderr, "airmon:", err)
		return 1
	}
	return 0
}

// run opens the I2C bus and measures until ctx is cancelled.
func run(ctx context.Context, busPath string, out io.Writer) error {
	dev, err := i2c.Open(busPath, scd4x.Address)
	if err != nil {
		return err
	}
	defer dev.Close()

	ticker := time.NewTicker(pollInterval)
	defer ticker.Stop()
	return monitor(ctx, scd4x.New(dev), ticker.C, out, time.Now)
}

// monitor starts periodic measurement, prints each new reading when tick
// fires, and stops measurement before it returns, also on error or when ctx is
// cancelled (Ctrl-C or a systemd stop).
func monitor(ctx context.Context, s sensor, tick <-chan time.Time, out io.Writer, now func() time.Time) (err error) {
	// A previous run may have left the sensor measuring; it ignores the start
	// command until measurement is stopped.
	if err := s.StopPeriodic(); err != nil {
		return err
	}
	if err := s.StartPeriodic(); err != nil {
		return err
	}
	defer func() {
		err = errors.Join(err, s.StopPeriodic())
	}()

	fmt.Fprintln(out, "measuring every 5 s (Ctrl-C to stop)")
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-tick:
		}
		ready, err := s.DataReady()
		if err != nil {
			return err
		}
		if !ready {
			continue
		}
		m, err := s.Read()
		if err != nil {
			return err
		}
		fmt.Fprintln(out, formatReading(now(), m))
	}
}

// formatReading renders one reading as a line of output, with a ventilation
// hint when CO2 is high.
func formatReading(at time.Time, m scd4x.Measurement) string {
	line := fmt.Sprintf("%s  CO2 %4d ppm  %5.1f °C  %5.1f %%RH",
		at.Format("2006-01-02 15:04:05"), m.CO2, m.Temperature, m.Humidity)
	if m.CO2 >= ventilateAt {
		line += "  換気して!"
	}
	return line
}
