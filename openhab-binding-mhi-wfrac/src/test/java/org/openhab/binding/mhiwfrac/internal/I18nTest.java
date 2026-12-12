/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal;

import static org.junit.jupiter.api.Assertions.*;

import java.io.IOException;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;

import javax.xml.parsers.DocumentBuilderFactory;

import org.junit.jupiter.api.Test;
import org.openhab.binding.mhiwfrac.internal.handler.MhiWfracHandlerTestAccess;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

/** The default translation file matches the XML descriptors and holds every status text key the code uses. */
class I18nTest {
    private static final Path OH_INF = Path.of("src/main/resources/OH-INF");
    private static final String B = "mhi-wfrac";

    private static Properties translations() throws IOException {
        Properties p = new Properties();
        try (Reader r = Files.newBufferedReader(OH_INF.resolve("i18n/" + B + ".properties"), StandardCharsets.UTF_8)) {
            p.load(r);
        }
        return p;
    }

    private static Document xml(String file) throws Exception {
        return DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(OH_INF.resolve(file).toFile());
    }

    private static String text(Element parent, String tag) {
        for (Node n = parent.getFirstChild(); n != null; n = n.getNextSibling()) {
            if (n instanceof Element e && tag.equals(e.getLocalName() != null ? e.getLocalName() : e.getTagName())) {
                return e.getTextContent().replaceAll("\\s+", " ").trim();
            }
        }
        return null;
    }

    private static void put(Map<String, String> m, String key, String value) {
        if (value != null) {
            m.put(key, value);
        }
    }

    private static Iterable<Element> elements(NodeList list) {
        return () -> Stream.iterate(0, i -> i < list.getLength(), i -> i + 1).map(i -> (Element) list.item(i))
                .iterator();
    }

    /** All keys the XML descriptors define, with their English text. */
    private static Map<String, String> expected() throws Exception {
        Map<String, String> m = new TreeMap<>();
        Element addon = xml("addon/addon.xml").getDocumentElement();
        put(m, "addon." + B + ".name", text(addon, "name"));
        put(m, "addon." + B + ".description", text(addon, "description"));

        Document things = xml("thing/thing-types.xml");
        for (String tag : new String[] { "thing-type", "bridge-type" }) {
            for (Element t : elements(things.getElementsByTagName(tag))) {
                String id = t.getAttribute("id");
                put(m, "thing-type." + B + "." + id + ".label", text(t, "label"));
                put(m, "thing-type." + B + "." + id + ".description", text(t, "description"));
                for (Element g : elements(t.getElementsByTagName("parameter-group"))) {
                    String k = "thing-type.config." + B + "." + id + ".group." + g.getAttribute("name");
                    put(m, k + ".label", text(g, "label"));
                    put(m, k + ".description", text(g, "description"));
                }
                for (Element p : elements(t.getElementsByTagName("parameter"))) {
                    String k = "thing-type.config." + B + "." + id + "." + p.getAttribute("name");
                    put(m, k + ".label", text(p, "label"));
                    put(m, k + ".description", text(p, "description"));
                }
            }
        }
        for (Element c : elements(things.getElementsByTagName("channel-type"))) {
            String k = "channel-type." + B + "." + c.getAttribute("id");
            put(m, k + ".label", text(c, "label"));
            put(m, k + ".description", text(c, "description"));
            for (Element o : elements(c.getElementsByTagName("option"))) {
                put(m, k + ".state.option." + o.getAttribute("value"), o.getTextContent().trim());
            }
        }
        return m;
    }

    @Test
    void translationsMatchDescriptors() throws Exception {
        Properties p = translations();
        Map<String, String> expected = expected();
        for (Map.Entry<String, String> e : expected.entrySet()) {
            assertEquals(e.getValue(), p.getProperty(e.getKey()), "translation of " + e.getKey());
        }
        for (String key : p.stringPropertyNames()) {
            assertTrue(expected.containsKey(key) || key.startsWith("offline.") || key.startsWith("online."),
                    "unused key " + key);
        }
    }

    @Test
    void statusTextKeysExist() throws Exception {
        Properties p = translations();
        Pattern use = Pattern.compile("\"(?:@text/)?((?:offline|online)\\.[a-z0-9.-]+)\"");
        int found = 0;
        try (Stream<Path> files = Files.walk(Path.of("src/main/java"))) {
            for (Path f : files.filter(x -> x.toString().endsWith(".java")).toList()) {
                Matcher m = use.matcher(Files.readString(f));
                while (m.find()) {
                    found++;
                    assertNotNull(p.getProperty(m.group(1)), m.group(1) + " used in " + f.getFileName());
                }
            }
        }
        assertEquals(5, found, "status text keys used in the code");
    }

    @Test
    void statusTextArgumentIsSafe() {
        assertEquals("@text/offline.x [\"a; 'b'\"]", MhiWfracHandlerTestAccess.statusText("offline.x", "a, \"b\""));
        assertEquals("@text/offline.x [\"\"]", MhiWfracHandlerTestAccess.statusText("offline.x", null));
    }

    /** Translated languages; English is the base file. */
    private static final Set<String> LANGUAGES = Set.of("bg", "ca", "cs", "da", "de", "el", "es", "fa", "fi", "fr",
            "he", "hu", "it", "lb", "lt", "lv", "nl", "no", "pl", "pt", "pt_BR", "sk", "sl", "sv", "tr", "uk", "zh");

    private static final Pattern PLACEHOLDER = Pattern.compile("\\{\\d+}");

    private static Map<String, Properties> languageFiles() throws IOException {
        Map<String, Properties> files = new TreeMap<>();
        Pattern name = Pattern.compile(Pattern.quote(B) + "_([A-Za-z_]+)\\.properties");
        try (Stream<Path> list = Files.list(OH_INF.resolve("i18n"))) {
            for (Path f : list.toList()) {
                Matcher m = name.matcher(f.getFileName().toString());
                if (m.matches()) {
                    Properties p = new Properties();
                    try (Reader r = Files.newBufferedReader(f, StandardCharsets.UTF_8)) {
                        p.load(r);
                    }
                    files.put(m.group(1), p);
                }
            }
        }
        return files;
    }

    private static Set<String> placeholders(String text) {
        Set<String> found = new TreeSet<>();
        Matcher m = PLACEHOLDER.matcher(text);
        while (m.find()) {
            found.add(m.group());
        }
        return found;
    }

    @Test
    void languageFilesAreComplete() throws Exception {
        Properties base = translations();
        Map<String, Properties> files = languageFiles();
        assertEquals(new TreeSet<>(LANGUAGES), files.keySet(), "language files");
        for (Map.Entry<String, Properties> file : files.entrySet()) {
            String lang = file.getKey();
            Properties p = file.getValue();
            assertEquals(new TreeSet<>(base.stringPropertyNames()), new TreeSet<>(p.stringPropertyNames()),
                    "keys of " + lang);
            for (String key : base.stringPropertyNames()) {
                String english = base.getProperty(key);
                String text = p.getProperty(key);
                assertFalse(text.isBlank(), lang + ": empty " + key);
                Set<String> args = placeholders(english);
                assertEquals(args, placeholders(text), lang + ": placeholders of " + key);
                if (!args.isEmpty()) {
                    // formatted with MessageFormat: a single straight quote would hide the rest of the text
                    assertFalse(text.replace("''", "").contains("'"), lang + ": single quote in " + key);
                }
            }
        }
    }
}
