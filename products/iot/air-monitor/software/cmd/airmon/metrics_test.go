package main

import (
	"bytes"
	"io"
	"math"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/hodanov/physical-lab/products/iot/air-monitor/software/internal/scd4x"
)

var sample = scd4x.Measurement{CO2: 1200, Temperature: 25, Humidity: 50}

func TestMetricsEmptyBeforeFirstReading(t *testing.T) {
	var buf bytes.Buffer
	if err := (&metrics{}).writeTo(&buf); err != nil {
		t.Fatal(err)
	}
	if buf.Len() != 0 {
		t.Errorf("wrote %q before any reading, want nothing", buf.String())
	}
}

func TestMetricsExposition(t *testing.T) {
	latest := &metrics{}
	latest.record(time.Unix(1797922641, 500_000_000), sample)

	var buf bytes.Buffer
	if err := latest.writeTo(&buf); err != nil {
		t.Fatal(err)
	}
	got := buf.String()
	for _, want := range []string{
		"# TYPE air_co2_ppm gauge\nair_co2_ppm 1200\n",
		"\nair_temperature_celsius 25\n",
		"\nair_relative_humidity_percent 50\n",
		"\nair_absolute_humidity_grams_per_cubic_meter 11.4",
		"\nair_last_reading_timestamp_seconds 1.7979226415e+09\n",
	} {
		if !strings.Contains(got, want) {
			t.Errorf("exposition is missing %q:\n%s", want, got)
		}
	}
	if n := strings.Count(got, "# HELP "); n != 5 {
		t.Errorf("got %d metrics, want 5", n)
	}
}

func TestMetricsKeepsTheLatestReading(t *testing.T) {
	latest := &metrics{}
	latest.record(time.Unix(1, 0), scd4x.Measurement{CO2: 500})
	latest.record(time.Unix(2, 0), scd4x.Measurement{CO2: 900})

	var buf bytes.Buffer
	if err := latest.writeTo(&buf); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(buf.String(), "\nair_co2_ppm 900\n") {
		t.Errorf("exposition = %q, want the newer CO2 value", buf.String())
	}
}

// failingWriter fails every write, like a scraper that hung up.
type failingWriter struct{}

func (failingWriter) Write([]byte) (int, error) { return 0, io.ErrClosedPipe }

func TestMetricsWriteError(t *testing.T) {
	latest := &metrics{}
	latest.record(time.Unix(1, 0), sample)
	if err := latest.writeTo(failingWriter{}); err == nil {
		t.Fatal("writeTo to a failing writer succeeded")
	}
}

func TestAbsoluteHumidity(t *testing.T) {
	tests := []struct {
		temperatureC, relativeHumidity, want float64
	}{
		{25, 50, 11.48},
		{20, 60, 10.35},
		{0, 100, 4.85},
		{25, 0, 0},
	}
	for _, tt := range tests {
		got := absoluteHumidity(tt.temperatureC, tt.relativeHumidity)
		if math.Abs(got-tt.want) > 0.02 {
			t.Errorf("absoluteHumidity(%v, %v) = %.3f, want %.2f", tt.temperatureC, tt.relativeHumidity, got, tt.want)
		}
	}
}

func TestMetricsHandler(t *testing.T) {
	latest := &metrics{}
	latest.record(time.Unix(1, 0), sample)
	rec := httptest.NewRecorder()

	latest.ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/metrics", nil))

	if ct := rec.Header().Get("Content-Type"); !strings.HasPrefix(ct, "text/plain; version=0.0.4") {
		t.Errorf("Content-Type = %q, want the Prometheus text format", ct)
	}
	if !strings.Contains(rec.Body.String(), "air_co2_ppm 1200") {
		t.Errorf("body = %q, want the CO2 sample", rec.Body.String())
	}
}

func TestServeMetricsOverHTTP(t *testing.T) {
	var config net.ListenConfig
	listener, err := config.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	latest := &metrics{}
	latest.record(time.Unix(1, 0), sample)
	shutdown := serve(t.Context(), listener, latest)
	url := "http://" + listener.Addr().String()
	client := &http.Client{Transport: &http.Transport{}}
	defer client.CloseIdleConnections()

	for _, tt := range []struct {
		method, path string
		wantStatus   int
	}{
		{http.MethodGet, "/metrics", http.StatusOK},
		{http.MethodPost, "/metrics", http.StatusMethodNotAllowed},
		{http.MethodGet, "/", http.StatusNotFound},
	} {
		req, err := http.NewRequestWithContext(t.Context(), tt.method, url+tt.path, nil)
		if err != nil {
			t.Fatal(err)
		}
		resp, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		// Read to the end so the next request reuses this connection.
		_, _ = io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
		if resp.StatusCode != tt.wantStatus {
			t.Errorf("%s %s = %d, want %d", tt.method, tt.path, resp.StatusCode, tt.wantStatus)
		}
	}

	if err := shutdown(); err != nil {
		t.Fatalf("shutdown() = %v", err)
	}
	var dialer net.Dialer
	if _, err := dialer.DialContext(t.Context(), "tcp", listener.Addr().String()); err == nil {
		t.Error("server still accepts connections after shutdown")
	}
}

// A client that starts a request and never finishes it must not keep airmon
// from stopping.
func TestShutdownClosesStalledConnections(t *testing.T) {
	defer func(d time.Duration) { shutdownTimeout = d }(shutdownTimeout)
	shutdownTimeout = 50 * time.Millisecond

	var config net.ListenConfig
	listener, err := config.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	shutdown := serve(t.Context(), listener, &metrics{})
	var dialer net.Dialer
	silent, err := dialer.DialContext(t.Context(), "tcp", listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer silent.Close()
	if _, err := silent.Write([]byte("GET /metrics HTTP/1.1\r\n")); err != nil {
		t.Fatal(err)
	}
	// Give the server time to accept the connection and start reading it.
	time.Sleep(100 * time.Millisecond)

	start := time.Now()
	if err := shutdown(); err != nil {
		t.Fatalf("shutdown() = %v, want nil", err)
	}
	if elapsed := time.Since(start); elapsed > time.Second {
		t.Errorf("shutdown took %v, want about %v", elapsed, shutdownTimeout)
	}
}

func TestServeMetricsBadAddress(t *testing.T) {
	if _, err := serveMetrics(t.Context(), "127.0.0.1:not-a-port", &metrics{}); err == nil {
		t.Fatal("serveMetrics on a bad address succeeded")
	}
}

func TestServeMetricsStartsAndStops(t *testing.T) {
	shutdown, err := serveMetrics(t.Context(), "127.0.0.1:0", &metrics{})
	if err != nil {
		t.Fatal(err)
	}
	if err := shutdown(); err != nil {
		t.Fatalf("shutdown() = %v", err)
	}
}

func TestReadingHandler(t *testing.T) {
	for _, printReadings := range []bool{true, false} {
		var out bytes.Buffer
		latest := &metrics{}
		readingHandler(printReadings, &out, latest)(time.Unix(1, 0), sample)

		if printed := out.Len() > 0; printed != printReadings {
			t.Errorf("printReadings=%v: printed=%v", printReadings, printed)
		}
		var buf bytes.Buffer
		if err := latest.writeTo(&buf); err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(buf.String(), "air_co2_ppm 1200") {
			t.Errorf("printReadings=%v: reading not recorded for /metrics", printReadings)
		}
	}
}
