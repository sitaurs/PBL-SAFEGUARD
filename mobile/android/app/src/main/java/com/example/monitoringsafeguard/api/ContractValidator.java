package com.example.monitoringsafeguard.api;
import org.json.*;
import java.io.IOException;
import java.util.*;
/** Small response validator for the types actually used by this contract, not a general JSON Schema engine. */
public final class ContractValidator {
    private static final JSONObject SHAPES;
    static {try{SHAPES=new JSONObject(ContractShapes.JSON);}catch(JSONException ex){throw new ExceptionInInitializerError(ex);}}
    private ContractValidator() {}
    public static void response(String method,String path,JSONObject value) throws IOException {
        try {
            JSONArray operations=SHAPES.getJSONArray("operations");
            for(int n=0;n<operations.length();n++){
                JSONArray op=operations.getJSONArray(n);
                if(method.equals(op.getString(0))&&path.matches(op.getString(1).replaceAll("\\{[^}]+\\}","[^/]+"))){
                    schema(op.getString(2),value);return;
                }
            }
        } catch(JSONException ex){throw new IOException("Definisi respons tidak valid.");}
    }
    public static void schema(String name,Object value)throws IOException {
        try{check(SHAPES.getJSONObject("schemas").getJSONObject(name),value,name,0);}
        catch(JSONException ex){throw new IOException("Respons tidak sesuai kontrak: "+name);}
    }
    private static void fail(String path)throws IOException{throw new IOException("Respons layanan tidak sesuai kontrak pada "+path+".");}
    private static void check(JSONObject schema,Object value,String path,int depth)throws IOException,JSONException {
        if(depth>32)fail(path);
        if(schema.has("$ref")){check(SHAPES.getJSONObject("schemas").getJSONObject(schema.getString("$ref").substring("#/components/schemas/".length())),value,path,depth+1);return;}
        JSONArray alternatives=schema.optJSONArray("anyOf");
        if(alternatives!=null){
            for(int n=0;n<alternatives.length();n++)try{check(alternatives.getJSONObject(n),value,path,depth+1);return;}catch(IOException ignored){}
            fail(path);return;
        }
        boolean nil=value==null||value==JSONObject.NULL;
        String type=schema.optString("type");
        if("null".equals(type)){if(!nil)fail(path);return;}
        if(nil)fail(path);
        if("object".equals(type)){
            if(!(value instanceof JSONObject))fail(path);JSONObject object=(JSONObject)value;
            JSONArray required=schema.optJSONArray("required");
            if(required!=null)for(int n=0;n<required.length();n++)if(!object.has(required.getString(n)))fail(path+"."+required.getString(n));
            JSONObject props=schema.optJSONObject("properties");
            if(props!=null)for(Iterator<String> keys=props.keys();keys.hasNext();){String key=keys.next();if(object.has(key))check(props.getJSONObject(key),object.get(key),path+"."+key,depth+1);}
        }else if("array".equals(type)){
            if(!(value instanceof JSONArray))fail(path);JSONArray array=(JSONArray)value;
            if(array.length()<schema.optInt("minItems",0)||array.length()>schema.optInt("maxItems",Integer.MAX_VALUE))fail(path);
            JSONObject item=schema.optJSONObject("items");
            if(item!=null)for(int n=0;n<array.length();n++)check(item,array.get(n),path+"["+n+"]",depth+1);
        }else if("string".equals(type)){
            if(!(value instanceof String))fail(path);String text=(String)value;
            if(text.length()<schema.optInt("minLength",0)||text.length()>schema.optInt("maxLength",Integer.MAX_VALUE))fail(path);
            if(schema.has("pattern")&&!text.matches(schema.getString("pattern")))fail(path);
            if("uuid".equals(schema.optString("format")))try{if(text.length()!=36||!UUID.fromString(text).toString().equalsIgnoreCase(text))fail(path);}catch(IllegalArgumentException ex){fail(path);}
            if("date-time".equals(schema.optString("format")))WireTime.parse(text);
        }else if("boolean".equals(type)){
            if(!(value instanceof Boolean))fail(path);
        }else if("integer".equals(type)||"number".equals(type)){
            if(!(value instanceof Number))fail(path);double number=((Number)value).doubleValue();
            if(!Double.isFinite(number)||("integer".equals(type)&&number!=Math.floor(number))||
                    number<schema.optDouble("minimum",Double.NEGATIVE_INFINITY)||number>schema.optDouble("maximum",Double.POSITIVE_INFINITY))fail(path);
        }
        JSONArray values=schema.optJSONArray("enum");
        if(values!=null){boolean found=false;for(int n=0;n<values.length();n++)if(values.get(n).equals(value))found=true;if(!found)fail(path);}
    }
}
