package i2c

import (
	"bytes"
	"errors"
	"io"
	"os"
	"testing"
)

// pipeDevice returns a Device that writes into one end of a pipe and reads
// from the other, standing in for an i2c-dev file.
func pipeDevice(t *testing.T) (*Device, *os.File, *os.File) {
	t.Helper()
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		r.Close()
		w.Close()
	})
	return &Device{f: w}, r, w
}

func TestDeviceWrite(t *testing.T) {
	dev, r, w := pipeDevice(t)
	if err := dev.Write([]byte{0x21, 0xb1}); err != nil {
		t.Fatal(err)
	}
	w.Close()
	got, err := io.ReadAll(r)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, []byte{0x21, 0xb1}) {
		t.Errorf("wrote % x, want 21 b1", got)
	}
}

func TestDeviceWriteToClosedFile(t *testing.T) {
	dev, _, _ := pipeDevice(t)
	if err := dev.Close(); err != nil {
		t.Fatal(err)
	}
	if err := dev.Write([]byte{0x00}); !errors.Is(err, os.ErrClosed) {
		t.Errorf("Write after Close = %v, want os.ErrClosed", err)
	}
}

func TestDeviceRead(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer w.Close()
	dev := &Device{f: r}
	defer dev.Close()
	if _, err := w.Write([]byte{1, 2, 3}); err != nil {
		t.Fatal(err)
	}

	got := make([]byte, 3)
	if err := dev.Read(got); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, []byte{1, 2, 3}) {
		t.Errorf("read % x, want 01 02 03", got)
	}
}

func TestDeviceReadShort(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	dev := &Device{f: r}
	defer dev.Close()
	if _, err := w.Write([]byte{1}); err != nil {
		t.Fatal(err)
	}
	w.Close()

	if err := dev.Read(make([]byte, 3)); !errors.Is(err, io.ErrUnexpectedEOF) {
		t.Errorf("Read of 3 bytes from 1 = %v, want io.ErrUnexpectedEOF", err)
	}
}

func TestOpenMissingPath(t *testing.T) {
	if _, err := Open(t.TempDir()+"/no-such-i2c", 0x62); err == nil {
		t.Fatal("Open of a missing path succeeded")
	}
}
