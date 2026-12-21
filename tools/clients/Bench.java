import io.github.andrei_tara.vectordb.VectorDB;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.Locale;

public class Bench {
    public static void main(String[] args) throws Exception {
        var data = ByteBuffer.wrap(Files.readAllBytes(Path.of("data/varied.bin")))
                .order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer();
        float[][] queries = new float[2048][96];
        for (float[] query : queries) data.get(query);
        var db = new VectorDB(Path.of(args[0]));
        var input = new BufferedReader(new InputStreamReader(System.in));
        try (var low = db.readSession(34, true); var high = db.readSession(96, true)) {
            for (var reader : new VectorDB.ReadSession[]{low, high}) {
                var digest = MessageDigest.getInstance("SHA-256");
                var pair = ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN);
                for (var query : queries) {
                    for (var hit : reader.search(query, 10)) {
                        pair.clear();
                        digest.update(pair.putLong(hit.id()).putDouble(hit.squaredDistance()).array());
                    }
                }
                System.out.println(HexFormat.of().formatHex(digest.digest()));
            }
            for (String line; (line = input.readLine()) != null;) {
                var reader = line.equals("34") ? low : high;
                long[] times = new long[queries.length];
                long start = System.nanoTime();
                for (int i = 0; i < queries.length; ++i) {
                    long t = System.nanoTime();
                    if (reader.search(queries[i], 10).size() != 10) throw new AssertionError();
                    times[i] = System.nanoTime() - t;
                }
                long elapsed = System.nanoTime() - start;
                Arrays.sort(times);
                System.out.printf(Locale.ROOT, "%f %f %f%n", times.length * 1e9 / elapsed,
                        times[(95 * times.length - 1) / 100] / 1e3,
                        times[(99 * times.length - 1) / 100] / 1e3);
            }
        }
    }
}
