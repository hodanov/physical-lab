// Command airmon reads CO2, temperature, and humidity from an SCD4x sensor,
// prints each reading, and can serve the latest one for Prometheus.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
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

// shutdownTimeout bounds how long the metrics server waits for a scrape in
// flight when airmon stops. After it, open connections are closed. It is a
// variable so tests can shorten it.
var shutdownTimeout = 2 * time.Second

// sensor is the part of *scd4x.Sensor that the monitor loop uses.
type sensor interface {
	StartPeriodic() error
	StopPeriodic() error
	DataReady() (bool, error)
	Read() (scd4x.Measurement, error)
}

// options are the command-line settings.
type options struct {
	bus           string
	listen        string
	printReadings bool
}

func main() {
	os.Exit(realMain(os.Args[1:], os.Stdout, os.Stderr))
}

// realMain returns the exit code, so that deferred cleanup runs before
// main calls os.Exit.
func realMain(args []string, stdout, stderr io.Writer) int {
	var opts options
	flags := flag.NewFlagSet("airmon", flag.ContinueOnError)
	flags.SetOutput(stderr)
	flags.StringVar(&opts.bus, "bus", "/dev/i2c-1", "I2C bus device")
	flags.StringVar(&opts.listen, "listen", "", "serve the latest reading for Prometheus at http://`ADDR`/metrics (off when empty)")
	flags.BoolVar(&opts.printReadings, "print", true, "print each reading")
	if err := flags.Parse(args); err != nil {
		return 2
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	if err := run(ctx, opts, stdout); err != nil {
		fmt.Fprintln(stderr, "airmon:", err)
		return 1
	}
	return 0
}

// run opens the I2C bus and measures until ctx is cancelled.
func run(ctx context.Context, opts options, out io.Writer) (err error) {
	dev, err := i2c.Open(opts.bus, scd4x.Address)
	if err != nil {
		return err
	}
	defer dev.Close()

	latest := &metrics{}
	if opts.listen != "" {
		shutdown, err := serveMetrics(ctx, opts.listen, latest)
		if err != nil {
			return err
		}
		defer func() {
			err = errors.Join(err, shutdown())
		}()
	}

	ticker := time.NewTicker(pollInterval)
	defer ticker.Stop()
	return monitor(ctx, scd4x.New(dev), ticker.C, time.Now, readingHandler(opts.printReadings, out, latest))
}

// readingHandler returns what to do with each reading: keep it for /metrics
// and, when printReadings is set, write it to out.
func readingHandler(printReadings bool, out io.Writer, latest *metrics) func(time.Time, scd4x.Measurement) {
	return func(at time.Time, m scd4x.Measurement) {
		latest.record(at, m)
		if printReadings {
			fmt.Fprintln(out, formatReading(at, m))
		}
	}
}

// serveMetrics serves latest at http://addr/metrics in the background. The
// returned function stops the server and reports why it stopped early, if it
// did.
func serveMetrics(ctx context.Context, addr string, latest *metrics) (shutdown func() error, err error) {
	var config net.ListenConfig
	listener, err := config.Listen(ctx, "tcp", addr)
	if err != nil {
		return nil, err
	}
	return serve(ctx, listener, latest), nil
}

// serve serves latest at /metrics on listener until the returned function
// is called. Shutting down waits up to shutdownTimeout for a scrape in flight,
// even after ctx is cancelled, and then closes whatever is still open: a
// connection that never sends a request would otherwise hold it up.
func serve(ctx context.Context, listener net.Listener, latest *metrics) (shutdown func() error) {
	mux := http.NewServeMux()
	mux.Handle("GET /metrics", latest)
	server := &http.Server{Handler: mux, ReadHeaderTimeout: 5 * time.Second}
	served := make(chan error, 1)
	go func() { served <- server.Serve(listener) }()

	return func() error {
		ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), shutdownTimeout)
		defer cancel()
		err := server.Shutdown(ctx)
		if errors.Is(err, context.DeadlineExceeded) {
			err = server.Close()
		}
		if serveErr := <-served; !errors.Is(serveErr, http.ErrServerClosed) {
			err = errors.Join(err, serveErr)
		}
		return err
	}
}

// monitor starts periodic measurement, hands each new reading to onReading
// when tick fires, and stops measurement before it returns, also on error or
// when ctx is cancelled (Ctrl-C or a systemd stop).
func monitor(ctx context.Context, s sensor, tick <-chan time.Time, now func() time.Time, onReading func(time.Time, scd4x.Measurement)) (err error) {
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
		onReading(now(), m)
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
