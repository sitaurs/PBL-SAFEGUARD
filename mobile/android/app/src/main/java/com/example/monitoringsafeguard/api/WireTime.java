package com.example.monitoringsafeguard.api;
import java.io.IOException;
import java.text.ParsePosition;
import java.text.SimpleDateFormat;
import java.util.*;
/** RFC3339 with explicit zone. No java.time dependency on Android 7. */
public final class WireTime {
    private WireTime() {}
    public static long parse(String text) throws IOException {
        if(text==null||!text.matches("\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,9})?(Z|[+-]\\d{2}:\\d{2})"))
            throw new IOException("Timestamp layanan tidak valid.");
        String normalized=text;
        int dot=text.indexOf('.');
        if(dot>=0) {
            int end=text.endsWith("Z")?text.length()-1:text.length()-6;
            String millis=(text.substring(dot+1,end)+"000").substring(0,3);
            normalized=text.substring(0,dot)+"."+millis+text.substring(end);
        }
        String pattern=dot>=0?"yyyy-MM-dd'T'HH:mm:ss.SSSXXX":"yyyy-MM-dd'T'HH:mm:ssXXX";
        SimpleDateFormat format=new SimpleDateFormat(pattern,Locale.ROOT);format.setLenient(false);
        ParsePosition position=new ParsePosition(0);Date value=format.parse(normalized,position);
        if(value==null||position.getIndex()!=normalized.length())throw new IOException("Timestamp layanan tidak valid.");
        return value.getTime();
    }
    public static String utc(long millis) {
        SimpleDateFormat f=new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'",Locale.ROOT);
        f.setTimeZone(TimeZone.getTimeZone("UTC"));return f.format(new Date(millis));
    }
    public static String display(String utc) {
        try { return java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.MEDIUM,java.text.DateFormat.SHORT).format(new Date(parse(utc))); }
        catch(IOException ex) { return "Belum tersedia"; }
    }
}
