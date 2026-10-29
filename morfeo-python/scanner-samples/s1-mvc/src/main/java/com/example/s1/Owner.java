package com.example.s1;
import jakarta.validation.constraints.NotBlank;
public class Owner {
  private Integer id; @NotBlank private String firstName; @NotBlank private String lastName; private String city;
  public Integer getId() { return id; } public void setId(Integer id) { this.id = id; }
  public String getFirstName() { return firstName; } public void setFirstName(String v) { firstName = v; }
  public String getLastName() { return lastName; } public void setLastName(String v) { lastName = v; }
  public String getCity() { return city; } public void setCity(String v) { city = v; }
}
