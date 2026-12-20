// Command airmon prints CO2, temperature, and humidity from an SCD4x sensor.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/hodanov/physical-lab/products/iot/air-monitor/software/internal/i2c"
	"github.com/hodanov/physical-lab/products/iot/air-monitor/software/internal/scd4x"
)

// ventilateAt is the CO2 level (ppm) at which the room needs fresh air.
const ventilateAt = 1000

func main() {
	os.Exit(realMain())
}

// realMain returns the exit code, so that deferred cleanup runs before
// main calls os.Exit.
func realMain() int {
	bus := flag.String("bus", "/dev/i2c-1", "I2C bus device")
	flag.Parse()

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	if err := run(ctx, *bus); err != nil {
		fmt.Fprintln(os.Stderr, "airmon:", err)
		return 1
	}
	return 0
}

func run(ctx context.Context, busPath string) (err error) {
	dev, err := i2c.Open(busPath, scd4x.Address)
	if err != nil {
		return err
	}
	defer dev.Close()

	sensor := scd4x.New(dev)
	// A previous run may have left the sensor measuring; it ignores the start
	// command until measurement is stopped.
	if err := sensor.StopPeriodic(); err != nil {
		return err
	}
	if err := sensor.StartPeriodic(); err != nil {
		return err
	}
	defer func() {
		err = errors.Join(err, sensor.StopPeriodic())
	}()

	fmt.Println("measuring every 5 s (Ctrl-C to stop)")
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
		}
		ready, err := sensor.DataReady()
		if err != nil {
			return err
		}
		if !ready {
			continue
		}
		m, err := sensor.Read()
		if err != nil {
			return err
		}
		line := fmt.Sprintf("%s  CO2 %4d ppm  %5.1f °C  %5.1f %%RH",
			time.Now().Format("2006-01-02 15:04:05"), m.CO2, m.Temperature, m.Humidity)
		if m.CO2 >= ventilateAt {
			line += "  換気して!"
		}
		fmt.Println(line)
	}
}
