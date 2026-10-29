package com.example.q1;
import jakarta.ws.rs.*;
import jakarta.ws.rs.core.MediaType;
import java.util.List;
import org.jboss.resteasy.reactive.*;
// Quarkus REST: @RestPath/@RestQuery/@RestHeader, and a path parameter without annotation
@Path("/accounts")
@Produces(MediaType.APPLICATION_JSON)
public class AccountResource {
  @GET public List<Account> list(@RestQuery String owner, @RestQuery @DefaultValue("0") int page) { return List.of(); }
  @GET @Path("/{iban}") public Account one(String iban, @RestHeader("X-Channel") String channel) { return null; }
  @POST public Account open(Account a) { return a; }
  @POST @Path("/{iban}/deposit") @Consumes(MediaType.APPLICATION_FORM_URLENCODED) public Account deposit(@RestPath String iban, @RestForm long cents) { return null; }
  @DELETE @Path("/{iban}") public void close(@RestPath String iban) { }
}
