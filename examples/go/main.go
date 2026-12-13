package main

import (
	"fmt"
	"log"
	"os"
	"time"

	"github.com/getsentry/sentry-go"
)

func main() {
	err := sentry.Init(sentry.ClientOptions{
		Dsn:         os.Getenv("SENTRY_DSN"),
		Environment: "testing",
	})
	if err != nil {
		log.Fatal(err)
	}
	id := sentry.CaptureException(fmt.Errorf("Go example"))
	if id == nil || !sentry.Flush(5*time.Second) {
		log.Fatal("event was not sent")
	}
	fmt.Println(*id)
}
