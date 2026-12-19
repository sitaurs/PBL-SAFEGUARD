package com.example.monitoringsafeguard.ui;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.*;
import android.widget.*;
import com.google.android.material.button.MaterialButton;
import com.google.android.material.card.MaterialCardView;
import java.text.SimpleDateFormat;
import java.util.*;

public final class Ui {
    public static final int INK=Color.rgb(35,39,45),MUTED=Color.rgb(100,91,82);
    public static final int RED=Color.rgb(180,49,49),GREEN=Color.rgb(30,107,72),AMBER=Color.rgb(158,93,21);
    public static final int PRIMARY=Color.rgb(185,71,0),LIME=Color.rgb(255,238,224),BG=Color.rgb(255,249,244),LINE=Color.rgb(238,222,209);
    private Ui(){}
    public static int dp(Context c,int n){return Math.round(n*c.getResources().getDisplayMetrics().density);}
    public static GradientDrawable background(int color,int radius,Context c){GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(c,radius));return d;}
    public static LinearLayout column(Context c){LinearLayout v=new LinearLayout(c);v.setOrientation(LinearLayout.VERTICAL);v.setLayoutParams(new LinearLayout.LayoutParams(-1,-2));return v;}
    public static LinearLayout row(Context c,LinearLayout parent){LinearLayout v=new LinearLayout(c);v.setOrientation(LinearLayout.HORIZONTAL);v.setGravity(Gravity.CENTER_VERTICAL);v.setLayoutParams(new LinearLayout.LayoutParams(-1,-2));parent.addView(v);return v;}
    public static LinearLayout card(Context c,LinearLayout parent){MaterialCardView box=new MaterialCardView(c);LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.topMargin=dp(c,12);box.setLayoutParams(lp);box.setRadius(dp(c,16));box.setCardElevation(0);box.setStrokeWidth(dp(c,1));box.setStrokeColor(LINE);box.setCardBackgroundColor(Color.WHITE);LinearLayout content=column(c);int p=dp(c,18);content.setPadding(p,p,p,p);box.addView(content);parent.addView(box);return content;}
    public static TextView text(Context c,LinearLayout parent,String value,int size,int color,boolean bold){TextView v=new TextView(c);v.setText(value);v.setTextSize(size);v.setTextColor(color);v.setLineSpacing(dp(c,3),1);v.setTypeface(Typeface.create("sans-serif",Typeface.BOLD));LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.bottomMargin=dp(c,6);v.setLayoutParams(lp);parent.addView(v);return v;}
    public static void title(Context c,LinearLayout parent,String value){TextView t=text(c,parent,value,25,INK,true);t.setLetterSpacing(-.025f);}
    public static void hint(Context c,LinearLayout parent,String value){text(c,parent,value,13,MUTED,false);}
    public static TextView chip(Context c,LinearLayout parent,String label,int color){TextView t=text(c,parent,label,11,color,true);t.setPadding(dp(c,10),dp(c,5),dp(c,10),dp(c,5));t.setBackground(background(Color.argb(20,Color.red(color),Color.green(color),Color.blue(color)),20,c));t.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));return t;}
    public static MaterialButton button(Context c,LinearLayout parent,String value,View.OnClickListener click){MaterialButton b=new MaterialButton(c);boolean secondary=value.startsWith("Kembali")||value.startsWith("Filter")||value.startsWith("Tambahkan")||value.startsWith("Ubah rentang");b.setText(value);b.setTextSize(14);b.setTypeface(Typeface.create("sans-serif",Typeface.BOLD));b.setAllCaps(false);b.setTextColor(secondary?PRIMARY:Color.WHITE);b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(secondary?LIME:PRIMARY));b.setCornerRadius(dp(c,14));b.setMinHeight(dp(c,48));LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.topMargin=dp(c,8);b.setLayoutParams(lp);parent.addView(b);b.setOnClickListener(click);return b;}
    public static void bindSpinner(Context c,Spinner spinner,List<String> labels){
        ArrayAdapter<String> a=new ArrayAdapter<String>(c,android.R.layout.simple_spinner_item,labels){
            private View bold(View v){if(v instanceof TextView)((TextView)v).setTypeface(Typeface.DEFAULT,Typeface.BOLD);return v;}
            @Override public View getView(int position,View reuse,ViewGroup parent){return bold(super.getView(position,reuse,parent));}
            @Override public View getDropDownView(int position,View reuse,ViewGroup parent){return bold(super.getDropDownView(position,reuse,parent));}
        };
        a.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);spinner.setAdapter(a);
    }
    public static String join(Iterable<String> values){StringBuilder s=new StringBuilder();for(String value:values){if(s.length()>0)s.append(", ");s.append(value);}return s.toString();}
    public static String time(long at){SimpleDateFormat f=new SimpleDateFormat("dd MMM yyyy, HH.mm 'WIB'",new Locale("id","ID"));f.setTimeZone(TimeZone.getTimeZone("Asia/Jakarta"));return f.format(new Date(at));}
    public static long startOfToday(){Calendar c=Calendar.getInstance(TimeZone.getTimeZone("Asia/Jakarta"));c.set(Calendar.HOUR_OF_DAY,0);c.set(Calendar.MINUTE,0);c.set(Calendar.SECOND,0);c.set(Calendar.MILLISECOND,0);return c.getTimeInMillis();}
}
