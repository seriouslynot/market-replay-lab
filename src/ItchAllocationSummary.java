import jdk.jfr.consumer.RecordingFile;
import java.io.IOException;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.Map;

/** Estimate allocation shares using JFR weights on the matching threads only. */
public final class ItchAllocationSummary {
    static final class Distribution {
        final Map<String, Long> weights = new HashMap<>();
        void add(String key, long weight) { weights.merge(key, weight, Long::sum); }
        void print(String field) {
            long total = weights.values().stream().mapToLong(Long::longValue).sum();
            weights.entrySet().stream().sorted(Map.Entry.<String,Long>comparingByValue().reversed())
                .limit(12).forEach(entry -> System.out.printf(java.util.Locale.ROOT,
                    "%s,%s,%d,%.2f%n",field,entry.getKey(),entry.getValue(),100.0*entry.getValue()/total));
        }
    }

    public static void main(String[] args) throws IOException {
        var types = new Distribution();
        var sites = new Distribution();
        long samples = 0;
        try (var input = new RecordingFile(Path.of(args[0]))) {
            while (input.hasMoreEvents()) {
                var e = input.readEvent();
                if (!e.getEventType().getName().equals("jdk.ObjectAllocationSample")
                        || e.getThread()==null || !e.getThread().getJavaName().startsWith("trial-")) continue;
                samples++;
                long weight = e.getLong("weight");
                types.add(e.getClass("objectClass").getName(),weight);
                String origin = "unknown";
                if (e.getStackTrace()!=null) for (var frame:e.getStackTrace().getFrames()) {
                    var method = frame.getMethod();
                    String name = method.getType().getName();
                    if (name.startsWith("com.fredlin.") || name.startsWith("Itch")) {
                        origin = name+"."+method.getName();
                        break;
                    }
                }
                sites.add(origin,weight);
            }
        }
        if (samples==0) throw new IOException("No worker allocation samples");
        System.err.println(samples+" worker samples");
        System.out.println("dimension,name,sample_weight,share_pct");
        sites.print("site");
        types.print("type");
    }
}
