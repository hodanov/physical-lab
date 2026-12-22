package main

import (
	"fmt"
	"io"
	"math"
	"net/http"
	"sync"
	"time"

	"github.com/hodanov/physical-lab/products/iot/air-monitor/software/internal/scd4x"
)

// Metric names exposed on /metrics. The pi-monitoring tests read these
// constants to check that its dashboards and rules only use real metrics.
const (
	metricCO2              = "air_co2_ppm"
	metricTemperature      = "air_temperature_celsius"
	metricHumidity         = "air_relative_humidity_percent"
	metricAbsoluteHumidity = "air_absolute_humidity_grams_per_cubic_meter"
	metricLastReading      = "air_last_reading_timestamp_seconds"
)

// metrics holds the latest reading for the Prometheus endpoint.
type metrics struct {
	mu   sync.Mutex
	last scd4x.Measurement
	at   time.Time
}

// record stores m as the latest reading taken at at.
func (r *metrics) record(at time.Time, m scd4x.Measurement) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.last, r.at = m, at
}

// writeTo renders the latest reading in the Prometheus text format. Before
// the first reading it writes nothing, so Prometheus sees no stale zeros.
func (r *metrics) writeTo(w io.Writer) error {
	r.mu.Lock()
	m, at := r.last, r.at
	r.mu.Unlock()
	if at.IsZero() {
		return nil
	}
	samples := []struct {
		name, help string
		value      float64
	}{
		{metricCO2, "CO2 concentration from the SCD40.", float64(m.CO2)},
		{metricTemperature, "Room temperature from the SCD40.", m.Temperature},
		{metricHumidity, "Room relative humidity from the SCD40.", m.Humidity},
		{metricAbsoluteHumidity, "Water vapour per cubic metre of room air, from temperature and humidity.", absoluteHumidity(m.Temperature, m.Humidity)},
		{metricLastReading, "Unix time of the latest reading.", float64(at.UnixMilli()) / 1000},
	}
	for _, s := range samples {
		if _, err := fmt.Fprintf(w, "# HELP %s %s\n# TYPE %s gauge\n%s %g\n", s.name, s.help, s.name, s.name, s.value); err != nil {
			return err
		}
	}
	return nil
}

// ServeHTTP serves the latest reading for Prometheus to scrape.
func (r *metrics) ServeHTTP(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	_ = r.writeTo(w) // a failed write means the scraper went away
}

// absoluteHumidity returns grams of water vapour per cubic metre of air from
// temperature (°C) and relative humidity (%), with the same Magnus formula as
// the outdoor weather collector so the two can be compared.
func absoluteHumidity(temperatureC, relativeHumidity float64) float64 {
	saturationHPa := 6.112 * math.Exp(17.62*temperatureC/(243.12+temperatureC))
	vapourPa := relativeHumidity / 100 * saturationHPa * 100
	const waterVapourGasConstant = 461.5 // J/(kg·K)
	return vapourPa / (waterVapourGasConstant * (temperatureC + 273.15)) * 1000
}
