import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;

/** Frame-type audit for a closing window from the same ITCH archive. */
final class CloseTypeAudit {
    private static final long SECOND = 1_000_000_000L;
    private static final char[] TYPES = "AFDUXECQP".toCharArray();
    public static void main(String[] args) throws IOException, InterruptedException {
        long start = LocalTime.parse(args[2]).toNanoOfDay();
        long end = LocalTime.parse(args[3]).toNanoOfDay();
        var buckets = new long[Math.toIntExact((end - start) / SECOND)][128];
        var process = new ProcessBuilder(args[1], "-d", "-c", "--verify", "-P", "6", "--", args[0])
                .redirectError(ProcessBuilder.Redirect.INHERIT).start();
        boolean reached = false;
        try (var feed = new ItchHistory.Feed(process.getInputStream())) {
            for (char type; (type = feed.nextOrEof()) != 0;) {
                long stamp = feed.time();
                if (stamp >= end) {
                    reached = true;
                    break;
                }
                if (stamp >= start && type < 128) buckets[(int) ((stamp - start) / SECOND)][type]++;
            }
        } finally {
            if (process.isAlive()) process.destroy();
            process.waitFor();
        }
        if (!reached) throw new IOException("Archive ended before the closing audit boundary");
        try (var output = Files.newBufferedWriter(Path.of(args[4]))) {
            output.write("time_et");
            for (char type : TYPES) output.write("," + type);
            output.write(",book_updates\n");
            for (int i = 0; i < buckets.length; i++) {
                output.write(LocalTime.ofNanoOfDay(start + i * SECOND).toString());
                long updates = 0;
                for (char type : TYPES) {
                    long count = buckets[i][type];
                    output.write("," + count);
                    if (ItchHistory.isBookUpdate(type)) updates += count;
                }
                output.write("," + updates + "\n");
            }
        }
    }
}
