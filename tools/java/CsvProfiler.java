import java.io.BufferedReader;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.function.Supplier;

/**
 * Profiles a CSV the way Durango's backend does (row count, column types, missing values),
 * but in plain Java with no dependencies, streaming one row at a time.
 *
 * Why it exists: a JVM reference for the planned Spark job (Spark runs on the JVM), and a
 * way to cross-check DuckDB's results. Each statistic is a small class behind one interface,
 * so adding a new one (min/max, distinct count...) never touches the reading loop.
 *
 * Run: java CsvProfiler.java data.csv
 */
public class CsvProfiler {

    /** One statistic about one column. Every value in the column is fed to accept(). */
    interface ColumnStat {
        void accept(String value); // value is null when the cell is empty
        String result();
    }

    /** Counts empty cells, like DuckDB's count(*) - count(col). */
    static class NullCount implements ColumnStat {
        private long nulls;

        public void accept(String value) {
            if (value == null) nulls++;
        }

        public String result() { return nulls == 0 ? "no missing" : nulls + " missing"; }
    }

    /** Narrows the column type as values arrive: BIGINT -> DOUBLE -> VARCHAR, or DATE. */
    static class TypeGuess implements ColumnStat {
        enum Type { UNKNOWN, BIGINT, DOUBLE, DATE, VARCHAR }

        private Type type = Type.UNKNOWN;

        public void accept(String value) {
            if (value == null || type == Type.VARCHAR) return;
            type = widen(type, typeOf(value));
        }

        public String result() { return type == Type.UNKNOWN ? "VARCHAR" : type.name(); }

        static Type typeOf(String v) {
            if (v.matches("-?\\d+")) return Type.BIGINT;
            if (v.matches("-?\\d*\\.\\d+([eE][-+]?\\d+)?")) return Type.DOUBLE;
            try {
                LocalDate.parse(v); // ISO yyyy-mm-dd
                return Type.DATE;
            } catch (DateTimeParseException e) {
                return Type.VARCHAR;
            }
        }

        static Type widen(Type current, Type next) {
            if (current == Type.UNKNOWN || current == next) return next;
            boolean numeric = (current == Type.BIGINT || current == Type.DOUBLE)
                    && (next == Type.BIGINT || next == Type.DOUBLE);
            return numeric ? Type.DOUBLE : Type.VARCHAR; // mixed types fall back to text
        }
    }

    /** Which statistics to compute for every column. Add one here and it shows up. */
    static final List<Supplier<ColumnStat>> STATS = List.of(TypeGuess::new, NullCount::new);

    public static void main(String[] args) throws IOException {
        if (args.length != 1) {
            System.err.println("usage: java CsvProfiler.java <file.csv|file.tsv>");
            System.exit(2);
        }
        Path file = Path.of(args[0]);
        char delimiter = file.toString().toLowerCase().endsWith(".tsv") ? '\t' : ',';

        try (BufferedReader reader = Files.newBufferedReader(file, StandardCharsets.UTF_8)) {
            String headerLine = reader.readLine();
            if (headerLine == null) {
                System.out.println("empty file");
                return;
            }
            List<String> header = parseLine(headerLine, delimiter);
            List<List<ColumnStat>> columns = new ArrayList<>();
            for (int i = 0; i < header.size(); i++) {
                List<ColumnStat> stats = new ArrayList<>();
                for (Supplier<ColumnStat> make : STATS) stats.add(make.get());
                columns.add(stats);
            }

            long rows = 0;
            for (String line; (line = reader.readLine()) != null; ) {
                if (line.isBlank()) continue;
                List<String> cells = parseLine(line, delimiter);
                for (int i = 0; i < columns.size(); i++) {
                    String cell = i < cells.size() ? cells.get(i) : "";
                    String value = cell.isEmpty() ? null : cell;
                    for (ColumnStat stat : columns.get(i)) stat.accept(value);
                }
                rows++;
            }

            System.out.printf("%s: %,d rows, %d columns%n", file.getFileName(), rows, header.size());
            for (int i = 0; i < header.size(); i++) {
                StringBuilder line = new StringBuilder(String.format("  %-20s", header.get(i)));
                for (ColumnStat stat : columns.get(i)) line.append(String.format("%-14s", stat.result()));
                System.out.println(line.toString().stripTrailing());
            }
        }
    }

    /** Splits one line on the delimiter, honoring "quoted, fields" and "" escapes. */
    static List<String> parseLine(String line, char delimiter) {
        List<String> out = new ArrayList<>();
        StringBuilder cell = new StringBuilder();
        boolean quoted = false;
        for (int i = 0; i < line.length(); i++) {
            char c = line.charAt(i);
            if (quoted) {
                if (c == '"' && i + 1 < line.length() && line.charAt(i + 1) == '"') {
                    cell.append('"');
                    i++;
                } else if (c == '"') {
                    quoted = false;
                } else {
                    cell.append(c);
                }
            } else if (c == '"') {
                quoted = true;
            } else if (c == delimiter) {
                out.add(cell.toString());
                cell.setLength(0);
            } else {
                cell.append(c);
            }
        }
        out.add(cell.toString());
        return out;
    }
}
