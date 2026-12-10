package com.example.monitoringsafeguard.ui;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;
import com.google.android.material.button.MaterialButton;
import com.google.android.material.card.MaterialCardView;
import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;

public final class Ui {
    public static final int INK = Color.rgb(15, 23, 42), MUTED = Color.rgb(71, 85, 105);
    public static final int RED = Color.rgb(185, 28, 28), GREEN = Color.rgb(21, 128, 61);
    public static final int AMBER = Color.rgb(146, 64, 14);
    private Ui() {}
    public static int dp(Context c, int size) { return Math.round(size * c.getResources().getDisplayMetrics().density); }
    public static LinearLayout column(Context c) {
        LinearLayout v = new LinearLayout(c); v.setOrientation(LinearLayout.VERTICAL);
        v.setLayoutParams(new LinearLayout.LayoutParams(-1, -2)); return v;
    }
    public static LinearLayout card(Context c, LinearLayout parent) {
        MaterialCardView card = new MaterialCardView(c);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(c, 12); card.setLayoutParams(lp);
        card.setRadius(dp(c, 12)); card.setCardElevation(0);
        card.setStrokeWidth(dp(c, 1)); card.setStrokeColor(Color.rgb(226, 232, 240));
        card.setCardBackgroundColor(Color.WHITE);
        LinearLayout content = column(c); int p = dp(c, 16); content.setPadding(p, p, p, p);
        card.addView(content); parent.addView(card); return content;
    }
    public static TextView text(Context c, LinearLayout parent, String value, int size, int color, boolean bold) {
        TextView v = new TextView(c); v.setText(value); v.setTextSize(size); v.setTextColor(color);
        v.setLineSpacing(dp(c, 3), 1); v.setTextIsSelectable(false);
        if (bold) v.setTypeface(null, Typeface.BOLD);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(c, 6); v.setLayoutParams(lp); parent.addView(v); return v;
    }
    public static void title(Context c, LinearLayout parent, String value) { text(c, parent, value, 23, INK, true); }
    public static void hint(Context c, LinearLayout parent, String value) { text(c, parent, value, 13, MUTED, false); }
    public static MaterialButton button(Context c, LinearLayout parent, String value, View.OnClickListener action) {
        MaterialButton b = new MaterialButton(c);
        b.setText(value); b.setAllCaps(false); b.setTextColor(Color.WHITE);
        b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(INK));
        b.setCornerRadius(dp(c, 8));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(c, 6); b.setLayoutParams(lp); parent.addView(b);
        b.setOnClickListener(action); return b;
    }
    public static void bindSpinner(Context c, Spinner spinner, List<String> labels) {
        ArrayAdapter<String> adapter = new ArrayAdapter<>(c, android.R.layout.simple_spinner_item, labels);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spinner.setAdapter(adapter);
    }
    public static String join(Iterable<String> values) {
        StringBuilder out = new StringBuilder();
        for (String value : values) {
            if (out.length() > 0) out.append(", ");
            out.append(value);
        }
        return out.toString();
    }
    public static String time(long at) {
        SimpleDateFormat f = new SimpleDateFormat("dd MMM yyyy, HH.mm 'WIB'", new Locale("id", "ID"));
        f.setTimeZone(TimeZone.getTimeZone("Asia/Jakarta")); return f.format(new Date(at));
    }
    public static long startOfToday() {
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("Asia/Jakarta"));
        c.set(Calendar.HOUR_OF_DAY, 0); c.set(Calendar.MINUTE, 0); c.set(Calendar.SECOND, 0); c.set(Calendar.MILLISECOND, 0);
        return c.getTimeInMillis();
    }
}
