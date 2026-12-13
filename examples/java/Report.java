import io.sentry.Sentry;
import io.sentry.protocol.SentryId;

public class Report {
    public static void main(String[] args) {
        Sentry.init(options -> {
            options.setDsn(System.getenv("SENTRY_DSN"));
            options.setEnvironment("testing");
        });
        try {
            SentryId id = Sentry.captureException(new IllegalArgumentException("Java example"));
            Sentry.flush(5000);
            System.out.println(id);
        } finally {
            Sentry.close();
        }
    }
}
