package dev.standupless.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import org.junit.BeforeClass;
import org.junit.Test;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

/**
 * Guards {@code mobile/ios/App/App/Info.plist}: iPhones stay in portrait, iPads rotate freely and
 * keep multitasking, and the camera and microphone an upload can open each say what they are for.
 */
public class IosInfoPlistTest {

    private static final String PLIST_PATH = "../../ios/App/App/Info.plist";

    private static Element plistDict;

    /**
     * Parses the iOS Info.plist once for every test.
     *
     * @throws Exception if the plist cannot be read or parsed
     */
    @BeforeClass
    public static void parsePlist() throws Exception {
        File plist = new File(PLIST_PATH);
        assertTrue("Info.plist not found at " + plist.getAbsolutePath(), plist.isFile());
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        factory.setValidating(false);
        DocumentBuilder builder = factory.newDocumentBuilder();
        Document document = builder.parse(plist);
        plistDict = firstChildElement(document.getDocumentElement());
        assertNotNull("Info.plist has no top-level dict", plistDict);
        assertEquals("dict", plistDict.getTagName());
    }

    /** iPhones support portrait only. */
    @Test
    public void iphoneSupportsPortraitOnly() {
        assertEquals(
                List.of("UIInterfaceOrientationPortrait"),
                stringArray("UISupportedInterfaceOrientations"));
    }

    /** iPads support all four orientations. */
    @Test
    public void ipadSupportsAllOrientations() {
        List<String> orientations = stringArray("UISupportedInterfaceOrientations~ipad");
        assertEquals(4, orientations.size());
        assertTrue(
                orientations.containsAll(
                        Arrays.asList(
                                "UIInterfaceOrientationPortrait",
                                "UIInterfaceOrientationPortraitUpsideDown",
                                "UIInterfaceOrientationLandscapeLeft",
                                "UIInterfaceOrientationLandscapeRight")));
    }

    /** iPad multitasking stays enabled because UIRequiresFullScreen is absent or false. */
    @Test
    public void ipadMultitaskingIsNotDisabled() {
        Element value = valueFor("UIRequiresFullScreen");
        if (value != null) {
            assertFalse("UIRequiresFullScreen must be absent or false", value.getTagName().equals("true"));
        }
    }

    /** iOS ends an app that opens the camera or microphone without this text. */
    @Test
    public void captureForUploadsSaysWhatItIsFor() {
        for (String key : List.of("NSCameraUsageDescription", "NSMicrophoneUsageDescription")) {
            Element value = valueFor(key);
            assertNotNull(key + " is missing from Info.plist", value);
            assertEquals(key + " is not a string", "string", value.getTagName());
            assertFalse(key + " is empty", value.getTextContent().isBlank());
        }
    }

    /**
     * Reads a string array value from the plist's top-level dict.
     *
     * @param key the plist key
     * @return the array's strings in order
     */
    private static List<String> stringArray(String key) {
        Element value = valueFor(key);
        assertNotNull(key + " is missing from Info.plist", value);
        assertEquals(key + " is not an array", "array", value.getTagName());
        List<String> strings = new ArrayList<>();
        for (Element item = firstChildElement(value); item != null; item = nextSiblingElement(item)) {
            assertEquals(key + " holds a non-string entry", "string", item.getTagName());
            strings.add(item.getTextContent().trim());
        }
        return strings;
    }

    /**
     * Finds the value element that follows a key in the plist's top-level dict.
     *
     * @param key the plist key
     * @return the value element, or null when the key is absent
     */
    private static Element valueFor(String key) {
        NodeList keys = plistDict.getElementsByTagName("key");
        for (int i = 0; i < keys.getLength(); i++) {
            Node node = keys.item(i);
            if (node.getParentNode() == plistDict && key.equals(node.getTextContent().trim())) {
                return nextSiblingElement((Element) node);
            }
        }
        return null;
    }

    /**
     * Returns the first element child of a node.
     *
     * @param parent the node to search
     * @return the first element child, or null when there is none
     */
    private static Element firstChildElement(Node parent) {
        for (Node child = parent.getFirstChild(); child != null; child = child.getNextSibling()) {
            if (child instanceof Element) {
                return (Element) child;
            }
        }
        return null;
    }

    /**
     * Returns the next element sibling of an element.
     *
     * @param element the element to start from
     * @return the next element sibling, or null when there is none
     */
    private static Element nextSiblingElement(Element element) {
        for (Node next = element.getNextSibling(); next != null; next = next.getNextSibling()) {
            if (next instanceof Element) {
                return (Element) next;
            }
        }
        return null;
    }
}
